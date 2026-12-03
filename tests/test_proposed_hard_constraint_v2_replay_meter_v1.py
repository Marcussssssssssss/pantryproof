"""Independent V201 budget boundaries and exact source-binding regressions."""

import asyncio
import builtins
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from copy import copy
from dataclasses import replace
from decimal import Decimal
from itertools import product
from unittest.mock import patch

import pytest

from pipeline.proposed import hard_constraint_contracts_v2 as v2
from pipeline.proposed import hard_constraint_v2_replay_meter_v1 as replay
from pipeline.proposed.contracts import CandidateRecordV1, PreliminaryRankV1, SourceCharacterSpanV1
import test_proposed_hard_constraint_contracts_v2 as fixtures
import test_proposed_hard_constraint_operand_replay_meter_v1 as op_tests


Code = replay.HardConstraintV2ReplayCodeV1
State = v2.RuleOutcomeStateV2
Aggregate = v2.ConstraintAggregateStateV2


def profile(**limits):
    return replay.HardConstraintV2ReplayProfileV1(**(dict(
        max_int_bits=64, max_text_codepoints=4096, max_depth=32,
        max_tuple_arity=128, max_population=128, max_candidate_occurrences=4096,
        max_scan_items=100_000, max_profiles=10_000, max_rules=20_000, max_resources=20_000,
        max_resource_references=20_000, max_outcomes=10_000, max_result_validations=10_000,
        max_evidence=20_000, max_operand_replays=128, max_candidate_audit_replays=128,
        max_candidate_validations=10_000, max_provenance_validations=20_000,
        max_span_validations=20_000, max_rank_validations=10_000, max_configuration_validations=20_000,
        max_member_occurrences=100_000, max_token_occurrences=100_000, max_span_occurrences=100_000,
        max_set_probes=10_000_000, max_lookup_pairs=1_000_000, max_uniqueness_pairs=100_000,
        max_occurrences=1_000_000, max_comparison_work=75_000_000, max_records=4096,
        max_temporary_slots=20_000_000, max_work_units=150_000_000,
    ) | limits))


def scope(**limits):
    return replay.HardConstraintV2ReplayScopeV1(profile=profile(**limits))


@contextmanager
def selected(**limits):
    with op_tests.numeric_only():
        with scope(**limits) as meter:
            yield meter


def expect(code, limit=None):
    return pytest.raises(replay.HardConstraintV2ReplayErrorV1,
                         check=lambda exc: exc.code is code and exc.limit == limit)


def _case():
    case = fixtures.ProposedHardConstraintContractV2Tests()
    case.setUp()
    return case


def _profile(case, theta, minimal=False):
    if not minimal:
        return case.profile(theta=theta)
    rule = v2.HardConstraintRuleSpecV2(
        "SYNTHETIC", "1", 0, v2.RuleRequirementV2.MANDATORY, "synthetic:applicability",
    )
    return case.profile(theta=theta, rules=(rule,), resources=())


def _outcomes(case, candidate, c0, profile_ref, states):
    return tuple(case.outcome(candidate=candidate, c0=c0, profile=profile_ref,
                              rule_index=index, state=state)
                 for index, state in enumerate(states))


def _build(parent, candidate_audit, profile_ref, outcomes):
    return v2.build_source_bound_constraint_result_v2(
        constraint_result_id="synthetic-v201",
        operand_audit=parent, candidate_audit=candidate_audit,
        rule_profile_reference=profile_ref, rule_outcomes=outcomes,
    )


@pytest.mark.parametrize("kind,index,states,expected,reason", [
    ("empty", 0, (State.PASS,), Aggregate.ELIGIBLE, "ALL_APPLICABLE_MANDATORY_RULES_PASSED"),
    ("one", 1, (State.PASS, State.PASS, State.FAIL), Aggregate.ELIGIBLE, "ALL_APPLICABLE_MANDATORY_RULES_PASSED"),
    ("two", 2, (State.UNAVAILABLE, State.FAIL, State.PASS), Aggregate.CONSTRAINT_REJECTED, "MANDATORY_RULE_FAILED"),
    ("empty", 0, (State.PASS, State.UNAVAILABLE, State.NOT_APPLICABLE),
     Aggregate.CONSTRAINT_UNAVAILABLE, "MANDATORY_RULE_UNAVAILABLE"),
    ("empty", 0, (State.NOT_APPLICABLE, State.NOT_APPLICABLE, State.PASS),
     Aggregate.CONSTRAINT_UNAVAILABLE, "NO_APPLICABLE_MANDATORY_RULE"),
])
def test_live_source_dispatch_counts_and_legacy_differential(kind, index, states, expected, reason):
    case = _case()
    with op_tests.prepared(kind, 3) as (parent, ledgers):
        owner, ids, pv, rank, lm, fn, hc = ledgers
        with op_tests.scope() as op:
            audit = op_tests.audit(parent)
            candidate_audit = audit.candidate_audits[index]
            c0 = parent.candidates[0]
            profile_ref = _profile(case, parent.theta_a_ref, len(states) == 1)
            outcomes = _outcomes(case, candidate_audit.candidate, c0, profile_ref, states)
            if State.UNAVAILABLE in states:
                index_of_unavailable = states.index(State.UNAVAILABLE)
                absent = replace(outcomes[index_of_unavailable], evidence_references=())
                outcomes = (*outcomes[:index_of_unavailable], absent, *outcomes[index_of_unavailable + 1:])
            baseline = _build(audit, candidate_audit, profile_ref, outcomes)
            serialized = v2.constraint_result_v2_to_json(baseline)
            before = (owner.division_calls, ids.usage(), pv.usage(), rank.usage(),
                      lm.usage(), fn.usage(), hc.usage(), op.usage())
            with scope() as meter:
                result = _build(audit, candidate_audit, profile_ref, outcomes)
                usage = meter.usage()
                count = len(outcomes)
                assert usage["max_profiles"] == 2 * (count + 1)
                assert usage["max_candidate_validations"] == 4 * count + 2
                assert usage["max_configuration_validations"] == 4 * count + 3
                assert usage["max_rules"] == 2 * count * (count + 1) + 2 * count
                assert usage["max_outcomes"] == 2 * count
                assert usage["max_evidence"] == 2 * sum(len(item.evidence_references) for item in outcomes)
                assert usage["max_rank_validations"] == (2 * count + 1 if index else 0)
                assert usage["max_operand_replays"] == usage["max_candidate_audit_replays"] == 1
                assert usage["max_result_validations"] == usage["max_records"] == 1
                assert op.usage()["max_upstream_replays"] == before[7]["max_upstream_replays"] + 1
                assert hc.usage()["max_upstream_replays"] > before[6]["max_upstream_replays"]
                assert fn.usage()["max_upstream_replays"] > before[5]["max_upstream_replays"]
                assert lm.usage()["max_upstream_replays"] > before[4]["max_upstream_replays"]
                assert ids.usage()["max_hash_calls"] > before[1]["max_hash_calls"]
                if index:
                    assert owner.division_calls > before[0]
                    assert pv.usage()["max_groups"] > before[2]["max_groups"]
                    assert rank.usage()["max_divisions"] > before[3]["max_divisions"]
                assert result.candidate is candidate_audit.candidate
                assert result.c0_candidate is c0
                assert result.rule_profile_reference is profile_ref
                assert result.theta_a_reference is parent.theta_a_ref
                assert all(a is b for a, b in zip(result.rule_outcomes, outcomes, strict=True))
                assert result.aggregate_state is expected and result.aggregate_reason.value == reason
                result.__post_init__()
                after = meter.usage()
                assert after["max_result_validations"] == 2
                assert after["max_candidate_validations"] - usage["max_candidate_validations"] == 2 * (count + 1)
                assert after["max_operand_replays"] == 1
            assert result == baseline
            assert v2.constraint_result_v2_to_json(result) == serialized


@pytest.mark.parametrize("allowance", [1, 2, 3])
def test_real_v1_candidate_dispatch_refuses_before_second_validator(allowance):
    case = _case()
    original = case.original()
    calls = []
    validate = CandidateRecordV1.__post_init__

    def observe(record):
        calls.append(record)
        return validate(record)

    with selected(max_candidate_validations=allowance) as meter:
        with patch.object(CandidateRecordV1, "__post_init__", observe):
            if allowance < 2:
                with expect(Code.RESOURCE_LIMIT, "max_candidate_validations"):
                    v2._validate_candidate_pair(original, original)
                assert meter.state == "FAILED"
                with expect(Code.SCOPE_CLOSED):
                    v2._validate_candidate_pair(original, original)
            else:
                v2._validate_candidate_pair(original, original)
        assert len(calls) == meter.usage()["max_candidate_validations"] == min(allowance, 2)
        assert all(record is original for record in calls)


@pytest.mark.parametrize("allowance", [1, 2, 3])
def test_v1_uniqueness_probe_reservation_precedes_candidate_validator(allowance):
    case = _case()
    original = case.original()
    # One provenance ID during candidate validation and one token ID in
    # its original provenance validator. Each singleton insert needs one probe.
    provenance = original.provenance[0]
    initial = type(provenance).__post_init__
    calls = []

    def observe(record):
        calls.append(record)
        return initial(record)

    with selected(max_set_probes=allowance) as meter:
        with patch.object(type(provenance), "__post_init__", observe):
            if allowance < 2:
                with expect(Code.RESOURCE_LIMIT, "max_set_probes"):
                    v2._revalidate_candidate_v1(original, "candidate", v2.HardConstraintAuditIntegrityError)
            else:
                v2._revalidate_candidate_v1(original, "candidate", v2.HardConstraintAuditIntegrityError)
        assert len(calls) == int(allowance >= 2)
        assert meter.usage()["max_set_probes"] == min(allowance, 2)


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_actual_aliased_span_has_a_separate_dispatch_charge_each_time(budget):
    candidate = _case().original()
    span = candidate.provenance[0].source_spans[0]
    validate = SourceCharacterSpanV1.__post_init__
    seen = []

    def observe(value):
        seen.append(value)
        return validate(value)

    with selected(max_span_validations=budget) as meter:
        with patch.object(SourceCharacterSpanV1, "__post_init__", observe):
            if budget == 1:
                with expect(Code.RESOURCE_LIMIT, "max_span_validations"):
                    v2._validate_candidate_pair(candidate, candidate)
            else:
                v2._validate_candidate_pair(candidate, candidate)
        assert len(seen) == meter.usage()["max_span_validations"] == min(budget, 2)
        assert all(actual is span for actual in seen)


def test_all_two_mandatory_and_one_optional_state_combinations():
    case = _case()
    candidate = case.original()
    profile_ref = _profile(case, case.theta())
    audit_inputs = [
        (states, _outcomes(case, candidate, candidate, profile_ref, states))
        for states in product(tuple(State), repeat=3)
    ]
    severity = {
        State.FAIL: 3, State.UNAVAILABLE: 2, State.PASS: 1, State.NOT_APPLICABLE: 0,
    }
    result_at = (
        (Aggregate.CONSTRAINT_UNAVAILABLE, "NO_APPLICABLE_MANDATORY_RULE"),
        (Aggregate.ELIGIBLE, "ALL_APPLICABLE_MANDATORY_RULES_PASSED"),
        (Aggregate.CONSTRAINT_UNAVAILABLE, "MANDATORY_RULE_UNAVAILABLE"),
        (Aggregate.CONSTRAINT_REJECTED, "MANDATORY_RULE_FAILED"),
    )
    with selected() as meter:
        for states, outcomes in audit_inputs:
            state, reason = v2._expected_aggregate(profile_ref, outcomes)
            assert (state, reason.value) == result_at[max(map(severity.__getitem__, states[:2]))]
        # Reserve three candidates for the tuple and three full scans per call.
        assert meter.usage()["max_scan_items"] == 64 * 12


@pytest.mark.parametrize("allowance", [3, 4, 5])
def test_rule_position_tuple_reservation_precedes_range_materialization(allowance):
    rules = _case().profile().ordered_rule_specs[:2]
    # Two slots each for stored positions and expected positions.
    with selected(max_scan_items=allowance) as meter:
        with patch.object(replay, "range", wraps=builtins.range, create=True) as generated:
            if allowance < 4:
                with expect(Code.RESOURCE_LIMIT, "max_scan_items"):
                    replay.validate_rule_positions(rules)
                generated.assert_not_called()
            else:
                assert not replay.validate_rule_positions(rules)
                generated.assert_called_once_with(2)
                assert meter.usage()["max_scan_items"] == 4


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_resource_projection_precharges_actual_lookup_pairs(budget):
    resource = _case().profile().resource_references[0]
    id1 = resource.resource_reference_id
    id2 = id1 + "-second"
    second = replace(resource, resource_reference_id=id2)
    measured = []
    original = replay.equal

    def observe(left, right):
        measured.append((left, right))
        return original(left, right)

    with selected(max_lookup_pairs=budget) as meter, patch.object(replay, "equal", observe):
        if budget < 2:
            with expect(Code.RESOURCE_LIMIT, "max_lookup_pairs"):
                replay.project_resources((id2,), (resource, second))
            assert measured == [(id2, id1)]
        else:
            assert replay.project_resources((id2,), (resource, second))[0] is second
            assert measured == [(id2, id1), (id2, id2)]
        assert meter.usage()["max_lookup_pairs"] == min(budget, 2)


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_generated_resource_equality_reserves_both_operands(delta):
    original = _case().profile().resource_references[0]
    distinct = copy(original)
    # One record, seven string leaves, their exact lengths, twice.
    lengths = (
        len("resource:pantry-terms:v1") + len("PANTRY_TERMINOLOGY") + len("pantry-terms")
        + len("v1") + len("synthetic://pantry-terms/v1") + len("sha256:synthetic-resource") + 1
    )
    bound = 2 * (8 + lengths)
    calls = []
    validate = type(original).__eq__

    def observe(left, right):
        calls.append((left, right))
        return validate(left, right)

    with selected(max_comparison_work=bound + delta) as meter:
        with patch.object(type(original), "__eq__", observe):
            if delta < 0:
                with expect(Code.RESOURCE_LIMIT, "max_comparison_work"):
                    replay.not_equal(original, distinct)
                assert calls == []
            else:
                assert not replay.not_equal(original, distinct)
                assert len(calls) == 1 and calls[0][0] is original and calls[0][1] is distinct
                assert meter.usage()["max_comparison_work"] == bound


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_result_construction_capacity_checks_before_second_actual_allocation(budget):
    case = _case()
    with op_tests.prepared("empty", 1) as (parent, _):
        with op_tests.scope():
            audit = op_tests.audit(parent)
            candidate_audit = audit.candidate_audits[0]
            cand = candidate_audit.candidate
            declared = _profile(case, parent.theta_a_ref, minimal=True)
            outcomes = _outcomes(case, cand, cand, declared, (State.PASS,))
            init = v2.ConstraintResultV2.__init__
            entered = []

            def observe(obj, **values):
                entered.append(obj)
                return init(obj, **values)

            with scope(max_records=budget) as meter:
                with patch.object(v2.ConstraintResultV2, "__init__", observe):
                    _build(audit, candidate_audit, declared, outcomes)
                    if budget == 1:
                        with expect(Code.RESOURCE_LIMIT, "max_records"):
                            _build(audit, candidate_audit, declared, outcomes)
                    else:
                        _build(audit, candidate_audit, declared, outcomes)
                assert len(entered) == meter.usage()["max_records"] == min(budget, 2)


def test_standalone_v2_accepts_equal_distinct_copy_then_rejects_late_rule_drift():
    case = _case()
    c0 = case.original()
    profile_ref = _profile(case, case.theta())
    outcomes = _outcomes(case, c0, c0, profile_ref, (State.PASS, State.PASS, State.NOT_APPLICABLE))
    item = replace(outcomes[0], candidate=copy(c0), c0_candidate=copy(c0))
    result = v2.ConstraintResultV2(
        "synthetic-standalone", c0.receipt_id, c0.field_id, c0, c0, profile_ref.theta_a_reference,
        profile_ref, (item, *outcomes[1:]), Aggregate.ELIGIBLE,
        v2.ConstraintAggregateReasonV2.ALL_APPLICABLE_MANDATORY_RULES_PASSED,
    )
    assert result.rule_outcomes[0].candidate is not c0
    with selected() as meter:
        result.__post_init__()
        assert meter.usage()["max_operand_replays"] == 0
        old = result.rule_outcomes[-1]
        detached = copy(old)
        object.__setattr__(detached, "candidate", case.original(value="Late synthetic difference"))
        object.__setattr__(result, "rule_outcomes", (*result.rule_outcomes[:-1], detached))
        with pytest.raises(v2.HardConstraintAuditIntegrityError):
            result.__post_init__()
        assert meter.state == "FAILED"


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_evidence_key_pair_budget_and_duplicate_semantics(budget):
    # Per operation two actual keys require one bounded pair scan.
    keys = (("SOURCE", "a", None), ("SOURCE", "b", "1"))
    pair_type = tuple[str, str, str | None]
    run = replay._has_duplicate_ids_linear
    with selected(max_uniqueness_pairs=budget) as meter:
        with patch.object(replay, "_has_duplicate_ids_linear", wraps=run) as scan:
            assert not replay.has_duplicate_ids(keys, pair_type)
            duplicate = keys[1], keys[1]
            if budget == 1:
                with expect(Code.RESOURCE_LIMIT, "max_uniqueness_pairs"):
                    replay.has_duplicate_ids(duplicate, pair_type)
            else:
                assert replay.has_duplicate_ids(duplicate, pair_type)
            assert scan.call_count == meter.usage()["max_uniqueness_pairs"] == min(budget, 2)


@pytest.mark.parametrize("defect,match", [
    ("detach-audit", "not the exact D3 aggregate member"),
    ("c0", "c0 is not the exact D3 permanent c0"),
    ("missing", "exactly one outcome"),
    ("extra", "exactly one outcome"),
    ("order", "preserve declared profile order"),
    ("duplicate", "values must be unique"),
    ("resource", "resources do not match"),
    ("theta", "differs from the live D3 context"),
])
def test_source_bound_malformed_prefix_retains_typed_rejection(defect, match):
    case = _case()
    with op_tests.prepared("empty", 1) as (parent, _):
        with op_tests.scope():
            audit = op_tests.audit(parent)
            candidate_audit = audit.candidate_audits[0]
            cand = candidate_audit.candidate
            theta = parent.theta_a_ref
            if defect == "theta":
                theta = replace(theta, configuration_id="different-synthetic-theta")
            declared = _profile(case, theta)
            outcomes = _outcomes(case, cand, cand, declared, (State.PASS, State.PASS, State.PASS))
            if defect == "detach-audit":
                candidate_audit = copy(candidate_audit)
            elif defect == "c0":
                outcomes = (replace(outcomes[0], c0_candidate=copy(cand)), *outcomes[1:])
            elif defect == "missing":
                outcomes = outcomes[:-1]
            elif defect == "extra":
                outcomes = (*outcomes, outcomes[-1])
            elif defect == "order":
                outcomes = tuple(reversed(outcomes))
            elif defect == "duplicate":
                outcomes = (*outcomes[:-1], replace(outcomes[-1], rule_outcome_id=outcomes[0].rule_outcome_id))
            elif defect == "resource":
                damaged = copy(outcomes[-1])
                object.__setattr__(damaged, "resource_references", ())
                outcomes = (*outcomes[:-1], damaged)
            with scope() as meter:
                result_type = v2.ConstraintResultV2
                with patch.object(result_type, "__init__") as constructor:
                    with pytest.raises(v2.HardConstraintV2Error, match=match):
                        _build(audit, candidate_audit, declared, outcomes)
                    constructor.assert_not_called()
                assert meter.state == "FAILED"
                assert meter.usage()["max_operand_replays"] == 1
                assert meter.usage()["max_result_validations"] == 0


@pytest.mark.parametrize("mode", ["encode", "decode", "value", "decimal", "object"])
def test_serialization_refusal_before_codec_access(mode):
    functions = {
        "encode": (v2.constraint_result_v2_to_json, (object(),)),
        "decode": (v2.constraint_result_v2_from_json, ("{}",)),
        "value": (v2._json_value, (object(),)),
        "decimal": (v2._decimal, ("1.0", "number")),
        "object": (v2._unique_json_object, ([("k", 0)],)),
    }
    function, args = functions[mode]
    with selected() as meter:
        with patch.object(v2.json, "dumps") as dump, patch.object(v2.json, "loads") as load:
            with expect(Code.SERIALIZATION_OUT_OF_SCOPE):
                function(*args)
            dump.assert_not_called()
            load.assert_not_called()
        assert meter.state == "FAILED"
        assert not any(meter.usage().values())


def test_unregistered_rank_refused_before_validator():
    candidate = _case().altered()
    rank = replace(candidate.preliminary_rank, normalized_edit_similarity=Decimal("0.7"))
    with selected(), patch.object(PreliminaryRankV1, "__post_init__") as validate:
        with expect(Code.INVALID_NUMERIC_OWNERSHIP):
            v2._revalidate_v1(rank, PreliminaryRankV1, "rank", v2.HardConstraintAuditIntegrityError)
        validate.assert_not_called()


def test_active_path_cycle_rejects_before_generated_comparison():
    declared = _case().profile()
    object.__setattr__(declared, "resource_references", (declared,))
    with selected(), patch.object(type(declared), "__eq__") as compare:
        with expect(Code.ACTIVE_PATH_CYCLE):
            replay.not_equal(declared, declared)
        compare.assert_not_called()


def test_required_scope_foreign_thread_and_task_failure_reuse():
    failed = scope()
    with expect(Code.OPERAND_SCOPE_REQUIRED):
        with failed:
            pytest.fail("no OP01 scope")
    with expect(Code.INVALID_SCOPE):
        with failed:
            pytest.fail("failed scope was reused")

    async def exercise():
        with selected() as meter:
            def foreign():
                with expect(Code.FOREIGN_SCOPE):
                    v2.constraint_result_v2_from_json("{}")

            async def child():
                foreign()

            await asyncio.create_task(child())
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(copy_context().run, foreign).result()
            snapshot = meter.usage()
            snapshot["max_outcomes"] = 99
            assert meter.usage()["max_outcomes"] == 0
            with expect(Code.INVALID_SCOPE):
                with scope():
                    pytest.fail("nested V201 selection")
        with expect(Code.INVALID_SCOPE):
            with meter:
                pytest.fail("closed V201 scope reused")

    asyncio.run(exercise())

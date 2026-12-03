"""Synthetic FN01 differential tests and independent reservation oracles."""

import asyncio
import builtins
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from copy import copy
from dataclasses import fields, is_dataclass, replace
from decimal import Decimal
from unittest.mock import patch

import pytest

from pipeline.proposed import candidate_finalization as finalization
from pipeline.proposed import finalization_replay_meter_v1 as replay
from pipeline.proposed import limiting_replay_meter_v1 as lm01
from pipeline.proposed import provenance_replay_meter_v1 as pv01
from pipeline.proposed import ranking_replay_meter_v1 as r01
from pipeline.proposed.contracts import (
    CandidateLimitStatus,
    CandidateProvenanceV1,
    CandidateRecordV1,
    CandidateRole,
    SourceCharacterSpanV1,
    to_deterministic_json,
)
import test_proposed_limiting_replay_meter_v1 as limit_tests
import test_proposed_ranking_replay_meter_v1 as rank_tests


Code = replay.FinalizationReplayCodeV1
READY = finalization.CandidateFinalizationReadinessV0.RETAINED_SET_STRUCTURALLY_FINALIZED
BLOCKED = finalization.CandidateFinalizationReadinessV0.BLOCKED_BY_RETAINED_PROVENANCE
UNAVAILABLE = finalization.CandidateFinalizationReadinessV0.RANKING_UNAVAILABLE
COMPLETE = finalization.CandidateFinalizationCoverageStatusV0.COMPLETE_SHARED_LEDGER
INCOMPLETE = finalization.CandidateFinalizationCoverageStatusV0.INCOMPLETE_BLOCKED_PROVENANCE


def profile(**overrides):
    return replay.FinalizationReplayProfileV1(**(dict(
        max_int_bits=64, max_text_codepoints=4096, max_depth=32,
        max_tuple_arity=128, max_population=128, max_candidate_occurrences=4096,
        max_upstream_replays=64, max_scan_items=100_000, max_coverage_id_slots=100_000,
        max_shared_validations=10_000, max_provenance_validations=10_000,
        max_member_occurrences=100_000, max_set_probes=10_000_000,
        max_span_token_pairs=1_000_000, max_uniqueness_pairs=1_000_000,
        max_occurrences=1_000_000, max_comparison_work=20_000_000,
        max_records=4096, max_temporary_slots=20_000_000, max_work_units=100_000_000,
    ) | overrides))


def scope(**overrides):
    return replay.FinalizationReplayScopeV1(profile=profile(**overrides))


def expect(code, limit=None):
    return pytest.raises(replay.FinalizationReplayErrorV1,
                         check=lambda exc: exc.code is code and exc.limit == limit)


def upstream_parent(kind):
    case = limit_tests.fixture()
    if kind == "overflow-blocked":
        return case, case.mixed_materialized_and_blocked(blocked_first=False)
    if kind == "multiple-members":
        def build_seeds(_adapter, method):
            return tuple(
                case.fixture.seed(
                    method, suffix=suffix, source_kind=limit_tests.GENERIC,
                    proposed_value="shop",
                )
                for suffix in ("first", "second")
            )
        return case, case.ranking_from_builder(build_seeds)
    return case, limit_tests.parent(case, kind)


@contextmanager
def prepared(kind="two", limit=2):
    case, upstream = upstream_parent(kind)
    with rank_tests.selected() as upstream_ledgers:
        ranked = limit_tests.rank_in_owner(upstream)
        with limit_tests.scope() as lm:
            yield case.limit(ranked, limit), (*upstream_ledgers, lm)


@contextmanager
def selected(kind="two", limit=2, **overrides):
    with prepared(kind, limit) as (limited, ledgers):
        with scope(**overrides) as fn:
            yield limited, fn, ledgers


def materialize(limited):
    return finalization.materialize_ranked_candidate_records(limit_result=limited)


def shared_bytes(result):
    records = (result.original_candidate, result.retained_records, result.overflow_records, result.coverage)
    return to_deterministic_json(records).encode("utf-8")


@pytest.mark.parametrize("kind,limit,inside,outside,blocked_count,readiness", [
    ("empty", 1, 0, 0, 0, READY),
    ("one", 2, 1, 0, 0, READY),
    ("two", 3, 2, 0, 0, READY),
    ("one", 1, 0, 1, 0, READY),
    ("two", 1, 0, 2, 0, READY),
    ("two", 2, 1, 1, 0, READY),
    ("three", 2, 1, 2, 0, READY),
    ("tie", 2, 1, 1, 0, READY),
    ("selected-blocked", 2, 0, 1, 1, BLOCKED),
    ("overflow-blocked", 2, 1, 0, 1, READY),
    ("blocked", 2, 0, 0, 0, UNAVAILABLE),
    ("multiple-members", 2, 1, 0, 0, READY),
])
def test_differential_bytes_references_and_dispatch_counts(
    kind, limit, inside, outside, blocked_count, readiness,
):
    case, base = upstream_parent(kind)
    legacy = materialize(case.limit(base, limit))
    with selected(kind, limit) as (limited, fn, (owner, ids, pv, rm, lm)):
        before = owner.division_calls, ids.usage(), pv.usage(), rm.usage(), lm.usage()
        actual = materialize(limited)
        assert actual == legacy
        assert shared_bytes(actual) == shared_bytes(legacy)
        assert actual.original_candidate is limited.original_candidate
        assert actual.equivalent_to_c0 is limited.equivalent_to_c0
        assert actual.limit_result is limited
        assert actual.boundary_tie_audit is limited.boundary_tie_audit
        assert actual.ranking_blocks is limited.ranking_blocks
        assert actual.readiness is readiness
        assert len(actual.retained_records) == inside and len(actual.overflow_records) == outside
        assert len(actual.blocked_audits) == blocked_count
        covered = actual.retained_records + actual.overflow_records
        if readiness is UNAVAILABLE:
            assert len(actual.coverage.ranking_blocked_candidate_ids) == 1
        else:
            assert actual.coverage.status is (INCOMPLETE if blocked_count else COMPLETE)
        decisions = tuple(d for d in limited.decisions if d.provenance_status.value == "MATERIALIZED")
        for record, decision in zip(covered, decisions, strict=True):
            assert record.preliminary_rank is decision.ranked_candidate.preliminary_rank
            expected = decision.ranked_candidate.source_record.shared_provenance
            assert all(item is source for item, source in zip(record.provenance, expected, strict=True))
        blocked = tuple(d for d in limited.decisions if d.provenance_status.value == "BLOCKED")
        assert all(audit.decision is decision for audit, decision in
                   zip(actual.blocked_audits, blocked, strict=True))
        if kind == "multiple-members":
            assert len(covered[0].provenance) == 2
        if kind == "tie":
            assert actual.boundary_tie_audit.status.value == "TIE_GROUP_SPLIT"
        count = inside + outside
        n = len(limited.decisions) + len(limited.ranking_blocks)
        use = fn.usage()
        assert use["max_upstream_replays"] == 2
        assert use["max_shared_validations"] == 2 + 5 * count
        assert use["max_provenance_validations"] == sum(len(c.provenance) for c in covered)
        assert use["max_records"] == 3 + 2 * (count + blocked_count)
        assert lm.usage()["max_upstream_replays"] == before[4]["max_upstream_replays"] + 2
        assert rm.usage()["max_divisions"] == before[3]["max_divisions"] + 8 * n + 6 * blocked_count
        assert owner.division_calls == before[0] + 8 * n + 6 * blocked_count
        assert pv.usage()["max_groups"] == before[2]["max_groups"] + 2 * n
        assert ids.usage()["max_hash_calls"] > before[1]["max_hash_calls"]
        actual.__post_init__()
        assert fn.usage()["max_upstream_replays"] == 3
        assert fn.usage()["max_shared_validations"] == 3 + 8 * count


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_shared_constructor_is_not_called_after_reservation_refusal(budget):
    with selected("one", max_shared_validations=budget) as (limited, fn, _):
        construct = CandidateRecordV1.__init__
        calls = []

        def observe(record, *args, **kwargs):
            if kwargs.get("role") is CandidateRole.ALTERED:
                calls.append(record)
            return construct(record, *args, **kwargs)

        with patch.object(CandidateRecordV1, "__init__", observe):
            if budget < 3:
                with expect(Code.RESOURCE_LIMIT, "max_shared_validations"):
                    finalization._derive_finalization(limited)
                assert fn.state == "FAILED"
                with expect(Code.SCOPE_CLOSED):
                    materialize(limited)
            else:
                finalization._derive_finalization(limited)
        assert len(calls) == int(budget >= 2)
        assert fn.usage()["max_shared_validations"] == budget


def _admission_nodes(value):
    """Count occurrences in a genuine decision independently of the meter."""
    if is_dataclass(value):
        return 1 + sum(
            _admission_nodes(getattr(value, item.name))
            for item in fields(value) if item.compare
        )
    if type(value) is tuple:
        return 1 + sum(_admission_nodes(item) for item in value)
    return 1


@contextmanager
def _observe_materialized_buffers(meter=None):
    events = []
    field_order = (
        "candidate_id", "receipt_id", "field_id", "c0_candidate_id", "value",
        "normalized_dedup_key", "role", "provenance", "limit_status",
        "preliminary_rank", "overflow_reason", "record_version",
    )
    constructor = CandidateRecordV1.__init__

    def observe_dict(**values):
        events.append(("dictionary", meter.usage()["max_temporary_slots"] if meter else None))
        assert builtins.tuple(values) == field_order
        return builtins.dict(values)

    def observe_tuple(values):
        events.append(("field tuple", meter.usage()["max_temporary_slots"]))
        assert type(values) is type({}.values())
        return builtins.tuple(values)

    def observe_constructor(record, **values):
        events.append(("shared constructor", None))
        assert builtins.tuple(values) == field_order
        return constructor(record, **values)

    with (
        patch.object(finalization, "dict", observe_dict, create=True),
        patch.object(finalization, "tuple", observe_tuple, create=True),
        patch.object(CandidateRecordV1, "__init__", observe_constructor),
    ):
        yield events


@pytest.mark.parametrize("remaining", [11, 12, 13, 23, 24, 25])
def test_field_buffer_refusal_precedes_each_actual_allocation(remaining):
    with prepared("one") as (limited, _):
        decision = limited.decisions[0]
        # One slot per decision node, six for the three pairs of scalar
        # identity operands, then one slot per projected provenance member.
        preceding = _admission_nodes(decision) + 6 + len(decision.ranked_candidate.source_record.members)
        with scope(max_temporary_slots=preceding + remaining) as meter:
            with _observe_materialized_buffers(meter) as events:
                with expect(Code.RESOURCE_LIMIT, "max_temporary_slots"):
                    finalization._materialized_record(
                        decision=decision, original_candidate=limited.original_candidate,
                    )
                expected = []
                if remaining >= 12:
                    expected.append(("dictionary", preceding + 12))
                if remaining >= 24:
                    expected.append(("field tuple", preceding + 24))
                assert events == expected
                assert meter.state == "FAILED"
                with expect(Code.SCOPE_CLOSED):
                    finalization._materialized_record(
                        decision=decision, original_candidate=limited.original_candidate,
                    )
                assert events == expected
            assert meter.usage()["max_shared_validations"] == 0


def test_field_buffers_preserve_unmetered_and_selected_materialization():
    with prepared("one") as (limited, _):
        decision = limited.decisions[0]
        inputs = dict(decision=decision, original_candidate=limited.original_candidate)
        with _observe_materialized_buffers() as legacy_events:
            legacy = finalization._materialized_record(**inputs)
        assert legacy_events == [("dictionary", None), ("shared constructor", None)]

        preceding = _admission_nodes(decision) + 6 + len(decision.ranked_candidate.source_record.members)
        with scope() as meter, _observe_materialized_buffers(meter) as selected_events:
            selected_record = finalization._materialized_record(**inputs)
        assert selected_events == [
            ("dictionary", preceding + 12),
            ("field tuple", preceding + 24),
            ("shared constructor", None),
        ]
        assert selected_record == legacy
        assert to_deterministic_json(selected_record) == to_deterministic_json(legacy)
        assert selected_record.preliminary_rank is legacy.preliminary_rank
        assert all(a is b for a, b in zip(selected_record.provenance, legacy.provenance, strict=True))
        assert meter.usage()["max_shared_validations"] == 2


@pytest.mark.parametrize("budget", [1, 2, 3, 4, 5])
def test_guard_before_coverage_allocation_and_partition_tuples(budget):
    # Emit one materialized and one retained ID, then allocate two more IDs
    # in the independent concatenation and terminal coverage validation.
    with selected("one", max_coverage_id_slots=budget) as (limited, fn, _):
        with patch.object(finalization, "_new_coverage", wraps=finalization._new_coverage) as make:
            if budget < 4:
                with expect(Code.RESOURCE_LIMIT, "max_coverage_id_slots"):
                    finalization._derive_finalization(limited)
            else:
                finalization._derive_finalization(limited)
                assert fn.usage()["max_coverage_id_slots"] == 4
        assert make.call_count == int(budget >= 2)


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_population_refusal_precedes_actual_limit_replay(budget):
    with selected("two", max_population=budget) as (limited, fn, _):
        original = type(limited).__post_init__
        calls = []

        def observe(actual):
            calls.append(actual)
            return original(actual)

        with patch.object(type(limited), "__post_init__", observe):
            if budget < 2:
                with expect(Code.RESOURCE_LIMIT, "max_population"):
                    finalization._derive_finalization(limited)
                assert calls == []
            else:
                finalization._derive_finalization(limited)
                assert len(calls) == 1 and calls[0] is limited
        assert fn.usage()["max_upstream_replays"] == len(calls)


def test_detached_rank_population_cannot_borrow_expected_limit_population():
    with selected("one", max_population=1) as (limited, fn, _):
        detached = copy(limited.ranking_result)
        rank = detached.ranked_candidates[0]
        object.__setattr__(detached, "ranked_candidates", (rank, rank))
        object.__setattr__(limited, "ranking_result", detached)
        with patch.object(type(limited), "__post_init__") as validate:
            with expect(Code.RESOURCE_LIMIT, "max_population"):
                materialize(limited)
            validate.assert_not_called()
        assert fn.usage()["max_upstream_replays"] == 0


def test_blocked_audits_invoke_each_actual_source_validator_three_times():
    with selected("selected-blocked") as (limited, _, _):
        decision = next(d for d in limited.decisions if d.provenance_status.value == "BLOCKED")
        ranked = decision.ranked_candidate
        source = ranked.source_record
        calls = []

        def spy(target):
            original = type(target).__post_init__

            def observe(actual):
                if actual is target:
                    calls.append(actual)
                return original(actual)

            return patch.object(type(target), "__post_init__", observe)

        with spy(decision), spy(ranked), spy(source):
            materialize(limited)
        assert len(calls) == 9
        assert all(actual is expected for actual, expected in
                   zip(calls, (decision, ranked, source) * 3, strict=True))


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_replay_limit_before_second_limit_validation(budget):
    with selected("empty", max_upstream_replays=budget) as (limited, fn, (owner, ids, pv, rm, lm)):
        before = lm.usage()["max_upstream_replays"]
        if budget == 1:
            with expect(Code.RESOURCE_LIMIT, "max_upstream_replays"):
                materialize(limited)
        else:
            materialize(limited)
        count = min(budget, 2)
        assert fn.usage()["max_upstream_replays"] == count
        assert lm.usage()["max_upstream_replays"] - before == count


@pytest.mark.parametrize("key,exact", [
    ("max_set_probes", 43), ("max_span_token_pairs", 4),
])
@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_per_member_contract_guard_precedes_shared_provenance_validation(key, exact, delta):
    # One candidate provenance ID costs one set probe. For two token IDs
    # the approved 8-slot probe bound is 2*(13+8)=42. Two spans can each
    # compare against both declared tokens, so reserve four pairs.
    with prepared("one") as (limited, _):
        decision = limited.decisions[0]
        original = materialize(limited).retained_records[0]
        member = replace(
            original.provenance[0],
            source_token_ids=("tok-a", "tok-b"),
            source_spans=(SourceCharacterSpanV1("tok-a", 0, 3, "abc"),
                          SourceCharacterSpanV1("tok-b", 0, 3, "xyz")),
        )
        actual = replace(original, provenance=(member,))
        validate = CandidateProvenanceV1.__post_init__
        calls = []

        def observe(record):
            calls.append(record)
            return validate(record)

        with scope(**{key: exact + delta}) as fn, patch.object(CandidateProvenanceV1, "__post_init__", observe):
            if delta < 0:
                with expect(Code.RESOURCE_LIMIT, key):
                    finalization._validate_shared_record_references(actual, decision)
                assert calls == []
                assert fn.usage()["max_provenance_validations"] == 0
            else:
                with pytest.raises(finalization.CandidateFinalizationIntegrityError,
                                   match="canonical upstream provenance members"):
                    finalization._validate_shared_record_references(actual, decision)
                assert len(calls) == 1 and calls[0] is member
                assert fn.usage()[key] == exact


@pytest.mark.parametrize("key,exact", [
    ("max_comparison_work", 14), ("max_work_units", 28),
    ("max_temporary_slots", 6), ("max_occurrences", 6),
])
@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_two_operand_weight_oracle(key, exact, delta):
    # Two distinct tuples. Each has node weight 1, string weight 4 and
    # integer weight 2. Admission is 3 + 2 + 2 work per tuple.
    left, right = ("abc", 1), tuple(["abc", 1])
    with selected("empty", **{key: exact + delta}) as (_, fn, _):
        if delta < 0:
            with expect(Code.RESOURCE_LIMIT, key):
                replay.equal(left, right)
            assert fn.usage()["max_comparison_work"] == 0
        else:
            assert replay.equal(left, right)
            assert fn.usage()[key] == exact


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_recursive_equality_sentinel_on_actual_coverage_record(delta):
    left = finalization.CandidateFinalizationCoverageV0(COMPLETE, (), (), (), (), (), ())
    right = copy(left)
    # Record, eight field nodes, the fixed version and status text.
    weight = 1 + 8 + len("candidate-finalization-record-v0") + len("COMPLETE_SHARED_LEDGER")
    validate = type(left).__eq__
    calls = []

    def observe(first, second):
        calls.append((first, second))
        return validate(first, second)

    with selected("empty", max_comparison_work=2 * weight + delta):
        with patch.object(type(left), "__eq__", observe):
            if delta < 0:
                with expect(Code.RESOURCE_LIMIT, "max_comparison_work"):
                    replay.equal(left, right)
                assert calls == []
            else:
                assert replay.equal(left, right)
                assert len(calls) == 1 and calls[0][0] is left and calls[0][1] is right


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_coverage_uniqueness_reserves_pairs_before_each_scan(budget):
    coverage = finalization.CandidateFinalizationCoverageV0(
        COMPLETE, ("retained", "overflow"), ("retained",), ("overflow",), (), (), (),
    )
    find = replay._has_duplicate_ids_linear
    pair_calls = []

    def observe(ids):
        if len(ids) == 2:
            pair_calls.append(ids)
        return find(ids)

    with selected("empty", max_uniqueness_pairs=budget) as (_, fn, _):
        with patch.object(replay, "_has_duplicate_ids_linear", observe):
            if budget < 2:
                with expect(Code.RESOURCE_LIMIT, "max_uniqueness_pairs"):
                    coverage.__post_init__()
            else:
                coverage.__post_init__()
        # One pair in the materialized ID check and one for the terminal tuple.
        assert len(pair_calls) == fn.usage()["max_uniqueness_pairs"] == min(budget, 2)


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_individual_member_revalidation_has_cumulative_allowance(budget):
    with prepared("multiple-members") as (limited, _):
        record = materialize(limited).retained_records[0]
        post_init = CandidateProvenanceV1.__post_init__
        calls = []

        def observe(member):
            calls.append(member)
            return post_init(member)

        with scope(max_provenance_validations=budget) as fn:
            with patch.object(CandidateProvenanceV1, "__post_init__", observe):
                if budget < 2:
                    with expect(Code.RESOURCE_LIMIT, "max_provenance_validations"):
                        finalization._validate_shared_record_references(record, limited.decisions[0])
                else:
                    finalization._validate_shared_record_references(record, limited.decisions[0])
            assert len(calls) == fn.usage()["max_provenance_validations"] == min(budget, 2)
            assert all(seen is original for seen, original in
                       zip(calls, record.provenance[:len(calls)], strict=True))


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_shared_set_resize_bound_precedes_constructor(delta):
    with prepared("one") as (limited, _):
        record = materialize(limited).retained_records[0]
        members = tuple(replace(record.provenance[0], provenance_id=f"synthetic-member-{i}")
                        for i in range(5))
        # Five inserts can cross the 8-slot threshold. Bound the largest
        # table by 32. Each insertion/reinsertion has at most 450 probes.
        # Reserve five inserts and up to five moves in each of five growths.
        expected = 13_500
        with scope(max_set_probes=expected + delta) as fn:
            with patch.object(CandidateRecordV1, "__init__", wraps=CandidateRecordV1.__init__) as construct:
                fields = tuple(getattr(record, name) for name in (
                    "candidate_id", "receipt_id", "field_id", "c0_candidate_id", "value",
                    "normalized_dedup_key", "role", "provenance", "limit_status",
                    "preliminary_rank", "overflow_reason", "record_version",
                ))
                fields = (*fields[:7], members, *fields[8:])
                if delta < 0:
                    with expect(Code.RESOURCE_LIMIT, "max_set_probes"):
                        replay.reserve_candidate_fields(fields, construct=True)
                    construct.assert_not_called()
                else:
                    replay.reserve_candidate_fields(fields, construct=True)
                    assert fn.usage()["max_set_probes"] == expected
                    result = object.__new__(CandidateRecordV1)
                    CandidateRecordV1.__init__(result, *fields)
                    construct.assert_called_once()
                    assert result.provenance == members


@pytest.mark.parametrize("key,exact,value", [
    ("max_int_bits", 2, 2),
    ("max_text_codepoints", 3, "abc"),
    ("max_depth", 2, ((1,),)),
    ("max_tuple_arity", 2, (1, 2)),
])
@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_exact_structural_boundaries(key, exact, value, delta):
    with selected("empty", **{key: exact + delta}) as (_, fn, _):
        if delta < 0:
            with expect(Code.RESOURCE_LIMIT, key):
                replay.equal(value, value)
            assert fn.usage()["max_comparison_work"] == 0
        else:
            assert replay.equal(value, value)
            assert fn.usage()["max_comparison_work"] > 0


@pytest.mark.parametrize("field,value", [
    ("max_records", True), ("max_population", 0), ("max_depth", 33),
    ("max_int_bits", 65), ("max_work_units", 2**31),
])
def test_profile_rejects_nonexact_or_out_of_range_limits(field, value):
    with expect(Code.INVALID_PROFILE):
        scope(**{field: value})


@pytest.mark.parametrize("defect", [
    "retained-missing", "overflow-missing", "duplicate-id", "limit-status",
    "overflow-reason", "coverage", "readiness", "wrong-type",
    "rank-ref", "member-ref", "receipt", "field",
])
def test_reconstruction_refuses_malformed_stored_outputs(defect):
    with selected() as (limited, fn, _):
        result = materialize(limited)
        if defect == "retained-missing":
            object.__setattr__(result, "retained_records", ())
        elif defect == "overflow-missing":
            object.__setattr__(result, "overflow_records", ())
        elif defect == "duplicate-id":
            object.__setattr__(result, "overflow_records", result.retained_records)
        elif defect == "coverage":
            changed = copy(result.coverage)
            old = changed.overflow_materialized_candidate_ids
            new = ("synthetic-unrelated",)
            object.__setattr__(changed, "overflow_materialized_candidate_ids", new)
            object.__setattr__(changed, "materialized_candidate_ids",
                               changed.retained_materialized_candidate_ids + new)
            assert old != new
            object.__setattr__(result, "coverage", changed)
        elif defect == "readiness":
            object.__setattr__(result, "readiness", UNAVAILABLE)
        elif defect == "wrong-type":
            object.__setattr__(result, "retained_records", (object(),))
        else:
            record = result.overflow_records[0] if defect == "overflow-reason" else result.retained_records[0]
            attribute, value = {
                "limit-status": ("limit_status", CandidateLimitStatus.LIMIT_OVERFLOW),
                "overflow-reason": ("overflow_reason", "SYNTHETIC_WRONG_REASON"),
                "rank-ref": ("preliminary_rank", copy(record.preliminary_rank)),
                "member-ref": ("provenance", (copy(record.provenance[0]),)),
                "receipt": ("receipt_id", "other-synthetic-receipt"),
                "field": ("field_id", "other-synthetic-field"),
            }[defect]
            object.__setattr__(record, attribute, value)
        if defect == "wrong-type":
            error = expect(Code.INVALID_SHAPE)
        else:
            match = {
                "rank-ref": "exact upstream rank object",
                "member-ref": "canonical upstream provenance members",
            }.get(defect, "deterministic projection")
            error = pytest.raises(finalization.CandidateFinalizationIntegrityError, match=match)
        with error:
            result.__post_init__()
        assert fn.usage()["max_upstream_replays"] == (2 if defect == "wrong-type" else 3)
        assert fn.state == "FAILED"


def test_exact_c0_substitution_fails_in_the_actual_limit_parent():
    with selected("empty") as (limited, fn, _):
        result = materialize(limited)
        detached = copy(limited)
        object.__setattr__(detached, "original_candidate", copy(limited.original_candidate))
        object.__setattr__(result, "limit_result", detached)
        with pytest.raises(finalization.CandidateFinalizationIntegrityError,
                           match="limiting result failed"):
            result.__post_init__()
        assert fn.usage()["max_upstream_replays"] == 3
        assert fn.usage()["max_shared_validations"] == 2


def test_duplicate_blocked_audit_does_not_preserve_full_partition():
    with selected("selected-blocked") as (limited, fn, _):
        result = materialize(limited)
        audit = result.blocked_audits[0]
        object.__setattr__(result, "blocked_audits", (audit, audit))
        with pytest.raises(finalization.CandidateFinalizationIntegrityError, match="deterministic projection"):
            result.__post_init__()
        assert fn.state == "FAILED"


def test_retained_detached_parent_and_value_equal_stored_record_are_replayed():
    with selected() as (limited, fn, (_, ids, pv, rm, lm)):
        result = materialize(limited)
        detached = copy(limited)
        object.__setattr__(result, "limit_result", detached)
        object.__setattr__(result, "retained_records", tuple(copy(rec) for rec in result.retained_records))
        seen = []
        validate = type(limited).__post_init__
        before = ids.usage(), pv.usage(), rm.usage(), lm.usage()

        def observe(actual):
            seen.append(actual)
            return validate(actual)

        with patch.object(type(limited), "__post_init__", observe):
            result.__post_init__()
        assert len(seen) == 1 and seen[0] is detached
        assert fn.usage()["max_upstream_replays"] == 3
        assert lm.usage()["max_upstream_replays"] == before[3]["max_upstream_replays"] + 1
        assert rm.usage()["max_divisions"] == before[2]["max_divisions"] + 8
        assert pv.usage()["max_groups"] == before[1]["max_groups"] + 2
        assert ids.usage()["max_hash_calls"] > before[0]["max_hash_calls"]


def test_repeated_member_aliases_are_paid_before_shared_duplicate_rejection():
    with prepared("one") as (limited, _):
        result = materialize(limited)
        record = copy(result.retained_records[0])
        member = record.provenance[0]
        object.__setattr__(record, "provenance", (member, member))
        with scope() as fn:
            with pytest.raises(finalization.CandidateFinalizationIntegrityError,
                               match="Shared candidate failed contract revalidation"):
                finalization._validate_shared_record_references(record, limited.decisions[0])
            assert fn.usage()["max_member_occurrences"] == 2
            assert fn.usage()["max_set_probes"] == 42
            assert fn.usage()["max_provenance_validations"] == 0


def test_opaque_decimal_refuses_before_shared_validation():
    with prepared("one") as (limited, _):
        result = materialize(limited)
        record = copy(result.retained_records[0])
        rank = copy(record.preliminary_rank)
        object.__setattr__(rank, "normalized_edit_similarity", Decimal("0.5"))
        object.__setattr__(record, "preliminary_rank", rank)
        with scope() as fn, patch.object(CandidateRecordV1, "__post_init__") as validate:
            with expect(Code.INVALID_NUMERIC_OWNERSHIP):
                finalization._validate_shared_record_references(record, limited.decisions[0])
            validate.assert_not_called()
            assert fn.state == "FAILED"


def test_active_path_cycle_refuses_and_stays_failed():
    coverage = finalization.CandidateFinalizationCoverageV0(COMPLETE, (), (), (), (), (), ())
    object.__setattr__(coverage, "materialized_candidate_ids", (coverage,))
    with selected("empty") as (limited, fn, _):
        with expect(Code.ACTIVE_PATH_CYCLE):
            replay.equal(coverage, coverage)
        assert fn.state == "FAILED"
        with expect(Code.SCOPE_CLOSED):
            materialize(limited)


def test_genuine_lm01_refusal_is_not_retried_without_meter():
    case, upstream = upstream_parent("empty")
    with rank_tests.selected():
        ranked = limit_tests.rank_in_owner(upstream)
        with limit_tests.scope(max_upstream_replays=2):
            limited = case.limit(ranked, 1)
            with scope() as fn:
                with patch.object(finalization, "_new_coverage") as coverage:
                    with pytest.raises(lm01.LimitingReplayErrorV1,
                                       check=lambda exc: exc.limit == "max_upstream_replays"):
                        materialize(limited)
                    coverage.assert_not_called()
                assert fn.state == "FAILED"
                assert fn.usage()["max_shared_validations"] == 0
                with expect(Code.SCOPE_CLOSED):
                    materialize(limited)


def test_scope_requires_lm01_and_refuses_thread_task_and_reentry():
    orphan = scope()
    with expect(Code.LIMITING_SCOPE_REQUIRED):
        with orphan:
            pytest.fail("FN01 entered without LM01")
    with expect(Code.INVALID_SCOPE):
        with orphan:
            pytest.fail("failed scope reentered")

    async def exercise():
        with selected("empty") as (limited, fn, _):
            def foreign():
                with expect(Code.FOREIGN_SCOPE):
                    materialize(limited)
                with expect(Code.FOREIGN_SCOPE):
                    fn.usage()

            async def child():
                foreign()

            await asyncio.create_task(child())
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(copy_context().run, foreign).result()
            with expect(Code.INVALID_SCOPE):
                with scope():
                    pytest.fail("nested scope entered")
            snapshot = fn.usage()
            snapshot["max_upstream_replays"] = -1
            assert fn.usage()["max_upstream_replays"] == 0
            materialize(limited)
        with expect(Code.INVALID_SCOPE):
            with fn:
                pytest.fail("closed scope reentered")

    asyncio.run(exercise())


def test_real_downstream_feature_replay_uses_all_six_live_ledgers():
    numeric = rank_tests.numeric
    original = numeric.census

    def observe(root, owner):
        with rank_tests.identity.Scope(profile=rank_tests.identity.profile()) as ids:
            with pv01.ProvenanceReplayScopeV1(profile=rank_tests.provenance_profile()) as pv:
                with r01.RankingReplayScopeV1(profile=rank_tests.profile()) as rm:
                    with limit_tests.scope() as lm, scope() as fn:
                        divisions = owner.division_calls
                        root.__post_init__()
                        assert owner.division_calls > divisions
                        assert ids.usage()["max_hash_calls"] > 0
                        assert pv.usage()["max_groups"] > 0
                        assert rm.usage()["max_divisions"] > 0
                        assert lm.usage()["max_upstream_replays"] > 0
                        assert fn.usage()["max_upstream_replays"] > 0
        return original(root, owner)

    with patch.object(numeric, "census", observe):
        numeric.build_graph(selected=True)

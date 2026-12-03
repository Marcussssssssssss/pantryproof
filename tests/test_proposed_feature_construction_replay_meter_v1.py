"""FC01 cost oracles over actual purchase-date D3, FR01, and V2 records."""

from contextlib import contextmanager, ExitStack
from contextvars import copy_context
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from dataclasses import replace
from decimal import Decimal
import asyncio
from unittest.mock import patch

import pytest

from pipeline.proposed import feature_construction as feature
from pipeline.proposed import feature_construction_replay_meter_v1 as meter
from pipeline.proposed import feature_readiness as readiness
from pipeline.proposed.contracts import CandidateRole, FEATURE_SLOT_ORDER
from pipeline.proposed.hard_constraint_contracts_v2 import ConstraintResultV2
from pipeline.proposed.hard_constraint_operands import HardConstraintOperandAuditResultV0
import test_proposed_feature_readiness_replay_meter_v1 as fr
from test_proposed_feature_construction import _TokenConfidenceLayoutFixture
import test_proposed_hard_constraint_operand_replay_meter_v1 as op
import test_proposed_hard_constraint_v2_replay_meter_v1 as v2
import test_proposed_owned_numeric_producer_v1 as numeric


Code = meter.FeatureConstructionReplayCodeV1
AVAILABLE = feature.FeatureValueAvailabilityV0.AVAILABLE
BASE = dict(
    max_depth=32, max_tuple_arity=128, max_text_codepoints=4096, max_integer_bits=64,
    max_occurrences=1_000_000, max_text_characters=10_000_000,
    max_reference_items=100_000, max_reference_pairs=100_000, max_identity_checks=100_000,
    max_retained_items=1000, max_filter_items=1000, max_duplicate_pairs=100_000,
    max_numeric_conversions=500, max_decimal_work=50_000_000, max_slot_groups=1000,
    max_slot_records=7000, max_vector_records=2000, max_result_records=100,
    max_slot_validations=20_000, max_vector_validations=4000, max_result_validations=100,
    max_parent_replays=1000, max_candidate_audit_replays=1000,
    max_shared_candidate_replays=1000, max_v2_replays=1000,
    max_readiness_replays=100, max_readiness_inspections=100, max_reconstructed_vectors=1000,
    max_comparison_work=100_000_000, max_temporary_slots=100_000_000, max_work_units=500_000_000,
)


def scope(**limits):
    return meter.FeatureConstructionReplayScopeV1(
        profile=meter.FeatureConstructionReplayProfileV1(**(BASE | limits))
    )


def fail(code, limit=None):
    return pytest.raises(meter.FeatureConstructionReplayErrorV1,
                         check=lambda exc: exc.code is code and exc.limit == limit)


def refuse(limit):
    return fail(Code.RESOURCE_LIMIT, limit)


def run(audit, results):
    return feature.construct_purchase_date_features_v0(operand_audit=audit, constraint_results=results)


@contextmanager
def graph(*, values=(), limit=3, confidence=0.91, extractor=None, invalid_original=False,
          own=True, fixture=None):
    fixture = numeric.TinyFixture(confidence) if fixture is None else fixture
    source = fixture.evidence()
    b2_result = numeric.extract_b2(source)
    output = b2_result.receipt_output
    target = replace(output.purchase_date, confidence=extractor,
                     value="31/02/2026" if invalid_original else output.purchase_date.value)
    output = replace(output, purchase_date=target)
    b2_result = replace(b2_result, receipt_output=output)
    adapter = numeric.adapt_b2_to_proposed(b2_result, numeric.apply_b3(b2_result))
    method = next(field for field in adapter.method_ready_fields if field.original_b2_field is target)
    if values:
        seeds = tuple(fixture.seed(method, suffix=f"fc01-{index}", proposed_value=value,
                                   source_kind=numeric.CandidateSourceKind.GENERIC_NORMALIZATION)
                      for index, value in enumerate(values))
        adapter, method = fixture.with_seeds(adapter, method, seeds)
    template = numeric.backend_integration_fixtures.ProposedBackendIntegrationTests.suspicion(method)
    fields = (output.store_name, target, *(field for row in output.items for field in row.fields),
              output.receipt_total)
    with ExitStack() as stack:
        if own:
            owner = stack.enter_context(numeric.Scope(
                profile=numeric.profile(), ocr_sources=source.tokens, extractor_sources=fields,
            ))
            def rule(old):
                return replace(old, threshold=owner.construct_decimal(sign=0, coefficient="50", quantum_exponent=-2),
                               domain_minimum=owner.construct_decimal(sign=0, coefficient="0", quantum_exponent=-2),
                               domain_maximum=owner.construct_decimal(sign=0, coefficient="100", quantum_exponent=-2))

            config = replace(
                template.configuration,
                ocr_confidence_rule=rule(template.configuration.ocr_confidence_rule),
                extractor_confidence_rule=rule(template.configuration.extractor_confidence_rule),
            )
            suspicion = numeric.detect_suspicion(method, template.context, config)
        else:
            owner, suspicion = None, template
        theta = suspicion.theta_a_ref
        audit, results = numeric._execute_purchase_date_observational_graph_v0(
            adapter_result=adapter, suspicion_result=suspicion,
            ranking_configuration=numeric.CandidateRankingConfigurationV0(theta_a_ref=theta),
            limiting_configuration=numeric.CandidateLimitingConfigurationV0(
                theta_a_ref=theta, candidate_limit=limit, fixture_reference="synthetic:fc01"),
            rule_profile_reference=numeric.backend_observational_fixtures.ProposedBackendObservationalPathTests.profile(theta),
            grammar_reference=numeric.PURCHASE_DATE_GRAMMAR_REFERENCE,
        )
        yield audit, results, owner


@contextmanager
def ledgers(*, fr_limits=None, v2_limits=None, with_fr=True, with_v2=True):
    fn = op.fn_tests
    rank = fn.rank_tests
    # A public FC01 call has up to 7 + 3e + 8n direct OP parent visits.
    # These are fixture-local budgets for replay of up to three candidates.
    with ExitStack() as s:
        s.enter_context(rank.identity.Scope(profile=rank.identity.profile(
            max_comparison_work=150_000_000, max_work_units=600_000_000, max_hash_calls=80_000)))
        s.enter_context(rank.provenance.ProvenanceReplayScopeV1(profile=rank.provenance_profile(
            max_comparison_work=150_000_000, max_work_units=600_000_000, max_hash_calls=80_000)))
        s.enter_context(rank.replay.RankingReplayScopeV1(profile=rank.profile(
            max_comparison_work=150_000_000, max_work_units=600_000_000, max_divisions=1024)))
        for upstream in (fn.limit_tests, fn):
            s.enter_context(upstream.scope(max_upstream_replays=128, max_comparison_work=300_000_000,
                                           max_work_units=600_000_000))
        s.enter_context(op.hc_tests.scope(max_upstream_replays=256, max_set_probes=100_000_000,
                                         max_comparison_work=700_000_000, max_work_units=1_200_000_000))
        operand = s.enter_context(op.scope(max_upstream_replays=128, max_set_probes=100_000_000,
                                           max_comparison_work=700_000_000, max_work_units=1_200_000_000))
        replay = s.enter_context(v2.scope(**(v2_limits or {}))) if with_v2 else None
        raw = s.enter_context(fr.scope(**(fr_limits or {}))) if with_fr else None
        yield operand, replay, raw


def snapshot(result):
    return (result.input_readiness._primitive_observation,
            tuple((v.candidate.candidate_id, tuple(
                (s.slot, numeric.atom(s.value), s.availability, s.reason, s.provenance_references)
                for s in v.slot_values)) for v in result.candidate_features))


@pytest.mark.parametrize(("options", "n", "eligible", "overflow"), [
    ({}, 1, 1, 0),
    ({"values": ("2026-10-25",), "extractor": 0.8}, 2, 2, 0),
    ({"values": ("31/02/2026", "2026-10-25")}, 3, 2, 0),
    ({"values": ("2026-10-25", "2026-10-26"), "limit": 2}, 2, 2, 1),
    ({"confidence": None}, 1, 1, 0),
    ({"invalid_original": True, "values": ("30/02/2026",)}, 2, 0, 0),
])
def test_genuine_differential_and_dispatch(options, n, eligible, overflow):
    with graph(**options, own=False) as (legacy_audit, legacy_results, _):
        expected = snapshot(run(legacy_audit, legacy_results))
    expected_counts = dict(
        max_parent_replays=2 + 3 * eligible, max_candidate_audit_replays=3 * eligible,
        max_shared_candidate_replays=3 * eligible, max_v2_replays=2 * n + 3 * eligible,
        max_readiness_replays=1, max_readiness_inspections=2, max_filter_items=2 * n,
        max_retained_items=2 * n, max_duplicate_pairs=2 * n * (n - 1), max_slot_groups=5 * eligible,
        max_slot_records=35 * eligible, max_slot_validations=56 * eligible,
        max_vector_records=2 * eligible, max_vector_validations=3 * eligible,
        max_reconstructed_vectors=eligible, max_result_validations=1, max_result_records=1,
    )
    limits = {name: count for name, count in expected_counts.items() if count}
    with graph(**options) as (audit, results, owner), ledgers() as (operand, constraints, raw), scope(**limits) as fc:
        current = run(audit, results)
        usage = fc.usage()
        assert current.operand_audit is current.input_readiness.operand_audit is audit
        assert current.constraint_results is results
        assert len(results) == n and len(current.candidate_features) == eligible
        assert len(audit.overflow_audit_records) == overflow
        assert audit.candidate_audits[0].candidate.role is CandidateRole.ORIGINAL
        assert snapshot(current) == expected
        assert {name: usage[name] for name in expected_counts} == expected_counts
        assert usage["max_parent_replays"] == 2 + 3 * eligible
        assert usage["max_candidate_audit_replays"] == usage["max_shared_candidate_replays"] == 3 * eligible
        assert usage["max_v2_replays"] == constraints.usage()["max_result_validations"] == 2 * n + 3 * eligible
        assert usage["max_readiness_replays"] == 1 and usage["max_readiness_inspections"] == 2
        assert raw.usage()["max_result_validations"] == 3
        assert operand.usage()["max_upstream_replays"] == 7 + 3 * eligible + 8 * n
        assert usage["max_filter_items"] == usage["max_retained_items"] == 2 * n
        assert usage["max_duplicate_pairs"] == 2 * n * (n - 1)
        assert usage["max_slot_groups"] == 5 * eligible
        assert usage["max_slot_records"] == 35 * eligible
        assert usage["max_slot_validations"] == 56 * eligible
        assert usage["max_vector_records"] == 2 * eligible
        assert usage["max_vector_validations"] == 3 * eligible
        assert usage["max_reconstructed_vectors"] == eligible
        assert usage["max_result_validations"] == usage["max_result_records"] == 1
        associations = tuple(zip(audit.candidate_audits, results, strict=True))
        admitted = [(audit_item, result) for audit_item, result in associations
                    if result.aggregate_state is feature.ConstraintAggregateStateV2.ELIGIBLE]
        for vector, (audit_item, result) in zip(current.candidate_features, admitted, strict=True):
            assert vector.candidate_audit is audit_item
            assert vector.constraint_result is result
            assert vector.candidate is audit_item.candidate is result.candidate
            assert result.c0_candidate is audit.candidate_audits[0].candidate
            assert vector.theta_a_reference is audit.hard_constraint_input.theta_a_ref
            assert tuple(item.slot for item in vector.slot_values) == FEATURE_SLOT_ORDER
            assert vector.slot_values[5].value == vector.slot_values[6].value == "NOT_APPLICABLE"
            assert vector.slot_values[0].provenance_references == audit.hard_constraint_input.method_ready_field.source_token_ids
            if vector.candidate.role is CandidateRole.ALTERED:
                assert vector.slot_values[2].value is vector.candidate.preliminary_rank.normalized_edit_similarity
            for slot in vector.slot_values:
                if type(slot.value) is Decimal:
                    assert owner.require_owned(slot.value) is slot.value


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_native_producer_prepaid_and_representation_preserved(offset):
    # Owner allowance: one plus 64 coefficient digits plus nine exponent bits.
    # Two domain comparisons at cost 74 squared each.
    exact = 2 * 74**2
    with graph(confidence=-0.0) as (audit, _, owner), ledgers(with_fr=False, with_v2=False), \
         scope(max_decimal_work=exact + offset) as fc:
        source = audit.hard_constraint_input.method_ready_field.source_tokens[0]
        with patch.object(type(owner), "confidence", autospec=True, side_effect=type(owner).confidence) as convert:
            if offset < 0:
                with refuse("max_decimal_work"):
                    feature._decimal_confidence(source.raw_confidence, source.token_id, source=source)
                convert.assert_not_called()
                assert fc.usage()["max_numeric_conversions"] == 0
            else:
                number = feature._decimal_confidence(source.raw_confidence, source.token_id, source=source)
                assert number.as_tuple() == Decimal("-0.0").as_tuple()
                convert.assert_called_once()
                assert fc.usage()["max_decimal_work"] == exact


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_reference_deduplication_and_atomic_work(offset):
    with op.numeric_only(), scope(max_reference_pairs=6 + offset) as fc, \
         patch.object(meter, "_deduplicate", wraps=meter._deduplicate) as dedup:
        if offset < 0:
            with refuse("max_reference_pairs"):
                feature._unique_references(("b", "a", "b", "b"))
            dedup.assert_not_called()
            assert fc.state == "FAILED"
        else:
            assert feature._unique_references(("b", "a", "b", "b")) == ("b", "a")
            dedup.assert_called_once()


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_two_actual_comparison_operands_and_sentinel(offset):
    # A three-character leaf weighs four; its one-entry tuple weighs six.
    a, b = ("abc",), tuple(["abc"])
    with op.numeric_only(), scope(max_comparison_work=24 + offset), \
         patch.object(meter, "_compare", wraps=meter._compare) as compare:
        if offset < 0:
            with refuse("max_comparison_work"):
                meter.different(a, b)
            compare.assert_not_called()
        else:
            assert not meter.different(a, b)
            compare.assert_called_once_with(a, b)


@pytest.mark.parametrize(("field", "demand"), [
    ("max_depth", 2), ("max_occurrences", 4), ("max_text_characters", 6),
    ("max_text_codepoints", 3), ("max_temporary_slots", 58), ("max_work_units", 68),
])
@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_tree_scan_and_scratch_bounds(field, demand, offset):
    # Each operand contains a tuple and a text leaf. Walking contributes
    # 2 nodes + 3 text slots per operand, then comparison contributes 48.
    # Per operand work is 5 + 1 at the root, and 6 + 10 at the leaf.
    with op.numeric_only(), scope(**{field: demand + offset}), \
         patch.object(meter, "_compare", wraps=meter._compare) as compare:
        if offset < 0:
            with refuse(field):
                meter.different(("abc",), ("abc",))
            compare.assert_not_called()
        else:
            assert not meter.different(("abc",), ("abc",))
            compare.assert_called_once()


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_reserved_fixed_slot_construction(offset):
    with graph() as (audit, _, _), ledgers(with_fr=False, with_v2=False), \
         scope(max_slot_records=7 + offset) as fc, \
         patch.object(feature.FeatureSlotValueV0, "__init__", autospec=True,
                      side_effect=feature.FeatureSlotValueV0.__init__) as make:
        if offset < 0:
            with refuse("max_slot_records"):
                feature._slot_values(audit, audit.candidate_audits[0])
            assert fc.state == "FAILED"
        else:
            assert len(feature._slot_values(audit, audit.candidate_audits[0])) == 7
        assert make.call_count == min(7 + offset, 7)


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_filter_bound_before_actual_loop(offset):
    with graph(values=("10/11/2026",)) as (audit, results, _), ledgers(), \
         scope(max_filter_items=2 + offset), \
         patch.object(feature, "_filter_vectors", return_value=()) as filter_loop:
        pairs = tuple(zip(audit.candidate_audits, results, strict=True))
        if offset < 0:
            with refuse("max_filter_items"):
                feature._expected_vectors(audit, pairs)
            filter_loop.assert_not_called()
        else:
            assert feature._expected_vectors(audit, pairs) == ()
            filter_loop.assert_called_once()


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_v2_calls_and_retained_preallocation(offset):
    with graph(values=("10/11/2026",)) as (audit, results, _), ledgers(), \
         scope(max_v2_replays=2 + offset), \
         patch.object(ConstraintResultV2, "__post_init__", autospec=True,
                      side_effect=ConstraintResultV2.__post_init__) as validate:
        if offset < 0:
            with refuse("max_v2_replays"):
                feature._validated_candidate_set(audit, results)
        else:
            assert len(feature._validated_candidate_set(audit, results)) == 2
        assert [call.args[0] is results[index] for index, call in enumerate(validate.call_args_list)] == [
            True
        ] * min(2, 2 + offset)


@pytest.mark.parametrize(("limit", "call"), [
    ("max_identity_checks", "identity"),
    ("max_duplicate_pairs", "duplicates"),
    ("max_slot_groups", "slots"),
    ("max_vector_records", "vectors"),
    ("max_reconstructed_vectors", "reconstruction"),
    ("max_result_records", "result"),
    ("max_readiness_replays", "saved-readiness"),
    ("max_readiness_inspections", "inspect-readiness"),
    ("max_parent_replays", "parent"),
])
def test_no_dispatch_after_cumulative_refusal(limit, call):
    with graph() as (audit, results, _):
        original = run(audit, results)
        with ledgers(), scope(**{limit: 1}) as fc:
            meter.reserve(**{limit: 1})
            pairs = tuple(zip(audit.candidate_audits, results, strict=True))
            targets = {
                "identity": (meter, "_identical", lambda: meter.same(audit, audit)),
                "duplicates": (meter, "_contains", lambda: meter.seen("a", ["b"])),
                "slots": (feature.FeatureSlotValueV0, "__init__", lambda: feature._slot_values(audit, pairs[0][0])),
                "vectors": (feature, "_slot_values", lambda: feature._expected_vectors(audit, pairs)),
                "reconstruction": (feature, "_slot_values", lambda: feature._expected_vectors(audit, pairs, reconstructing=True)),
                "result": (feature.FeatureConstructionResultV0, "__init__", lambda: run(audit, results)),
                "saved-readiness": (readiness.FeatureInputReadinessResultV0, "__post_init__", original.__post_init__),
                "inspect-readiness": (feature, "inspect_feature_input_readiness", lambda: run(audit, results)),
                "parent": (HardConstraintOperandAuditResultV0, "__post_init__", lambda: run(audit, results)),
            }
            obj, name, invoke = targets[call]
            with patch.object(obj, name) as protected:
                with refuse(limit):
                    invoke()
                protected.assert_not_called()
            assert fc.state == "FAILED"
            assert fc.usage()[limit] == 1


@pytest.mark.parametrize("defect", ["parent", "v2", "readiness", "c0", "candidate-order", "candidate",
                                    "population", "slot-order", "reason", "provenance", "theta",
                                    "number", "quantum", "numeric-type", "unowned", "cycle"])
def test_mutations_on_actual_graph_reject_without_selected_retry(defect):
    opts = {"values": ("10/11/2026",)} if defect == "candidate-order" else {}
    with graph(**opts) as (audit, results, owner):
        constructed = run(audit, results)
        vector = constructed.candidate_features[0]
        first = vector.slot_values[0]
        if defect == "parent":
            object.__setattr__(constructed, "operand_audit", copy(audit))
        elif defect == "v2":
            object.__setattr__(constructed, "constraint_results", (copy(results[0]),))
        elif defect == "readiness":
            object.__setattr__(constructed, "input_readiness", copy(constructed.input_readiness))
        elif defect == "c0":
            object.__setattr__(results[0], "c0_candidate", copy(results[0].c0_candidate))
        elif defect == "candidate-order":
            constructed = None
            results = results[::-1]
        elif defect == "candidate":
            object.__setattr__(vector, "candidate", copy(vector.candidate))
        elif defect == "population":
            object.__setattr__(constructed, "candidate_features", ())
        elif defect == "slot-order":
            object.__setattr__(vector, "slot_values", vector.slot_values[::-1])
        elif defect == "reason":
            object.__setattr__(first, "reason", feature.FeatureValueReasonV0.EXTRACTOR_CONFIDENCE_MISSING)
        elif defect == "provenance":
            object.__setattr__(first, "provenance_references", ("synthetic-detached-token",))
        elif defect == "theta":
            object.__setattr__(vector, "theta_a_reference", replace(vector.theta_a_reference, configuration_id="drift"))
        elif defect == "number":
            object.__setattr__(first, "value", owner.zero)
        elif defect == "quantum":
            object.__setattr__(first, "value", owner.construct_decimal(sign=0, coefficient="910", quantum_exponent=-3))
        elif defect == "numeric-type":
            assert vector.slot_values[2].value is owner.one
            object.__setattr__(vector.slot_values[2], "value", True)
        elif defect == "unowned":
            object.__setattr__(first, "value", Decimal("0.91"))
        else:
            object.__setattr__(first, "value", (first,))
        with ledgers(), scope() as fc:
            with pytest.raises((ValueError, meter.FeatureConstructionReplayErrorV1, numeric.Error)):
                run(audit, results) if constructed is None else constructed.__post_init__()
            assert fc.state == "FAILED"
            with fail(Code.INVALID_SCOPE):
                run(audit, results)


def test_distinct_equal_slots_and_direct_revalidation():
    with graph() as (audit, results, _):
        observed = run(audit, results)
        vector = observed.candidate_features[0]
        changed = tuple(copy(item) for item in vector.slot_values)
        object.__setattr__(vector, "slot_values", changed)
        with ledgers() as (operand, constraints, raw), scope() as fc:
            observed.__post_init__()
            assert vector.slot_values is changed
            assert fc.usage()["max_parent_replays"] == 3
            assert fc.usage()["max_v2_replays"] == constraints.usage()["max_result_validations"] == 3
            assert raw.usage()["max_result_validations"] == 2
            assert operand.usage()["max_upstream_replays"] == 11
            assert fc.usage()["max_slot_groups"] == 3


def test_late_duplicate_result_is_refused_after_two_genuine_replays():
    with graph(values=("10/11/2026",)) as (audit, results, _):
        duplicate = replace(results[1], constraint_result_id=results[0].constraint_result_id)
        with ledgers() as (_, vm, _), scope() as fc:
            with pytest.raises(feature.FeatureConstructionIntegrityError, match="values must be unique"):
                run(audit, (results[0], duplicate))
            assert vm.usage()["max_result_validations"] == 2
            assert fc.usage()["max_v2_replays"] == 2
            assert fc.usage()["max_vector_records"] == 0


def test_no_vector_for_genuine_ineligible_result():
    with graph(values=("31/02/2026",)) as (audit, results, _):
        assert results[1].aggregate_state is not feature.ConstraintAggregateStateV2.ELIGIBLE
        original = run(audit, results).candidate_features[0]
        with ledgers(with_fr=False), scope() as fc:
            with pytest.raises(feature.FeatureConstructionIntegrityError, match="Only an ELIGIBLE"):
                replace(original, candidate_audit=audit.candidate_audits[1],
                        candidate=results[1].candidate, constraint_result=results[1])
            assert fc.state == "FAILED"
            assert fc.usage()["max_slot_records"] == 0


def test_minimum_uses_all_exact_token_anchors_in_order():
    fixture = _TokenConfidenceLayoutFixture({"date-day": 0.8, "date-month": 0.2, "date-year": 0.9})
    with graph(fixture=fixture) as (audit, results, owner), ledgers(), scope() as fc:
        tokens = audit.hard_constraint_input.method_ready_field.source_tokens
        assert tuple(token.token_id for token in tokens) == ("date-day", "date-month", "date-year")
        value = run(audit, results).candidate_features[0].slot_values[0]
        assert value.value.as_tuple() == Decimal("0.2").as_tuple()
        assert owner.require_owned(value.value) is value.value
        assert value.provenance_references == tuple(token.token_id for token in tokens)
        assert fc.usage()["max_numeric_conversions"] == 15


@pytest.mark.parametrize(("dependency", "code"), [
    ("readiness", Code.READINESS_SCOPE_REQUIRED), ("constraints", Code.V2_SCOPE_REQUIRED),
])
def test_live_scope_required_at_entry(dependency, code):
    with graph() as (audit, results, _), \
         ledgers(with_fr=dependency != "readiness", with_v2=dependency != "constraints"), scope() as fc:
        with fail(code):
            run(audit, results)
        assert fc.usage()["max_parent_replays"] == 0


def test_upstream_fr01_and_v201_failures_stay_failed():
    with graph() as (audit, results, _), ledgers(fr_limits={"max_parent_replays": 1}), scope() as fc:
        with fr.refuse("max_parent_replays"):
            run(audit, results)
        assert fc.state == "FAILED" and fc.usage()["max_vector_records"] == 0
    with graph() as (audit, results, _), ledgers(v2_limits={"max_candidate_validations": 1}), scope() as fc:
        with v2.expect(v2.Code.RESOURCE_LIMIT, "max_candidate_validations"):
            run(audit, results)
        assert fc.state == "FAILED" and fc.usage()["max_vector_records"] == 0


def test_bad_native_value_and_unbound_source_fail_before_publication():
    class Hostile(float):
        def __str__(self):
            pytest.fail("untrusted numeric formatting ran")

    with op.numeric_only(), scope(), fail(Code.UNSUPPORTED_NUMBER):
        feature._decimal_confidence(Hostile(0.5), "source")
    with graph() as (audit, _, owner), ledgers(with_fr=False, with_v2=False), scope() as fc:
        source = audit.hard_constraint_input.method_ready_field.source_tokens[0]
        substituted = float("0.91")
        assert substituted == source.raw_confidence and substituted is not source.raw_confidence
        with numeric.expect_code(numeric.Code.SOURCE_BINDING_ERROR):
            feature._decimal_confidence(substituted, source.token_id, source=source)
        assert owner.state == "ABORTED" and fc.state == "FAILED"


def test_equal_detached_anchor_refused_before_numeric_producer():
    with graph() as (audit, _, owner), ledgers(with_fr=False, with_v2=False), scope(), \
         patch.object(type(owner), "confidence") as convert:
        source = audit.hard_constraint_input.method_ready_field.source_tokens[0]
        detached = copy(source)
        assert detached is not source and detached.raw_confidence is source.raw_confidence
        with fail(Code.INVALID_SOURCE_BINDING):
            feature._decimal_confidence(detached.raw_confidence, detached.token_id, source=detached)
        convert.assert_not_called()


def test_shape_and_cycle_caps_precede_comparison():
    with op.numeric_only(), scope(max_text_codepoints=2), refuse("max_text_codepoints"):
        meter.different("abc", "abc")
    with op.numeric_only(), scope(max_tuple_arity=1), refuse("max_tuple_arity"):
        meter.different(("a", "b"), ())
    slot = feature.FeatureSlotValueV0(FEATURE_SLOT_ORDER[0], "literal", AVAILABLE, ("ref",))
    object.__setattr__(slot, "value", (slot,))
    with op.numeric_only(), scope(), fail(Code.ACTIVE_PATH_CYCLE):
        meter.different(slot, slot)
    with op.numeric_only(), scope(max_depth=2), refuse("max_depth"):
        meter.different((("a",),), ())


def test_scope_lifecycle_and_reentry():
    with fail(Code.OPERAND_SCOPE_REQUIRED), scope():
        pytest.fail("FC01 opened without OP01")

    async def exercise():
        with graph() as (audit, results, _), ledgers(), scope() as fc:
            with fail(Code.INVALID_SCOPE), scope():
                pytest.fail("nested FC01 scope opened")
            with ThreadPoolExecutor(1) as pool:
                thread = pool.submit(copy_context().run, run, audit, results)
                with fail(Code.FOREIGN_SCOPE):
                    thread.result()

            async def task():
                return run(audit, results)

            with fail(Code.FOREIGN_SCOPE):
                await asyncio.create_task(task())
            before = fc.usage()
            with patch.object(feature, "_validated_candidate_set", side_effect=lambda *args: run(*args)) as reenter:
                with fail(Code.INVALID_SCOPE):
                    run(audit, results)
                reenter.assert_called_once()
            before["max_parent_replays"] = 77
            assert fc.usage()["max_parent_replays"] == 0
        with fail(Code.INVALID_SCOPE), fc:
            pytest.fail("a failed scope was reused")

    asyncio.run(exercise())

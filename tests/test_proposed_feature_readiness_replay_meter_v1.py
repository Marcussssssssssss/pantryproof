"""Independent logical-work boundaries on genuine readiness and D3 records."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from copy import copy
from dataclasses import replace
from unittest.mock import patch

import pytest

from pipeline import contracts as b2
from pipeline.proposed import feature_readiness as readiness
from pipeline.proposed import feature_readiness_replay_meter_v1 as meter
from pipeline.proposed.contracts import FEATURE_SLOT_ORDER
import test_proposed_feature_readiness as fixtures
import test_proposed_hard_constraint_operand_replay_meter_v1 as upstream
from test_proposed_candidate_deduplication import _SyntheticCandidateFixture


Code = meter.FeatureReadinessReplayCodeV1
Kind = readiness.InputFactKindV0
Presence = readiness.InputFactPresenceV0


def scope(**limits):
    return meter.FeatureReadinessReplayScopeV1(profile=meter.FeatureReadinessReplayProfileV1(**(dict(
        max_depth=32, max_int_bits=64, max_text_codepoints=4096, max_tuple_arity=128,
        max_occurrences=1_000_000, max_text_characters=10_000_000,
        max_reference_items=100_000, max_reference_pairs=100_000, max_tokens=10_000,
        max_polygon_points=20_000, max_coordinates=40_000, max_constructed_facts=20_000,
        max_slot_tuples=2000, max_slots=14_000, max_candidate_records=1000, max_result_records=100,
        max_parent_replays=1024, max_candidate_audit_replays=1024, max_shared_candidate_replays=1024,
        max_fact_validations=100_000, max_slot_validations=20_000, max_candidate_validations=2000,
        max_result_validations=1000, max_fingerprints=20_000, max_fingerprint_chars=1_000_000,
        max_fingerprint_bytes=1_000_000, max_format_work=100_000_000, max_identity_pairs=100_000,
        max_comparison_work=100_000_000, max_primitive_tuples=100_000,
        max_temporary_slots=50_000_000, max_work_units=500_000_000,
    ) | limits)))


def refuse(name):
    return pytest.raises(meter.FeatureReadinessReplayErrorV1,
                         check=lambda exc: exc.code is Code.RESOURCE_LIMIT and exc.limit == name)


def inspect(parent):
    return readiness.inspect_feature_input_readiness(operand_audit=parent)


@contextmanager
def actual(kind="empty", capacity=1, receipt="standard", *, op_limits=None):
    # A complete FR01 inspection can replay HC01 more times than OP01's own
    # focused-test fixture. These larger allowances are fixture-local.
    if receipt == "standard":
        with upstream.hc_tests.prepared(kind, capacity) as (final, ledgers):
            with upstream.hc_tests.scope(max_set_probes=50_000_000,
                                         max_comparison_work=300_000_000,
                                         max_work_units=600_000_000) as hc:
                with upstream.scope(**(op_limits or {})) as op:
                    yield upstream.audit(upstream.hc_tests.prepare(final)), (*ledgers, hc), op
    else:
        with upstream.prepared(kind, capacity, receipt) as (context, ledgers):
            with upstream.scope(**(op_limits or {})) as op:
                yield upstream.audit(context), ledgers, op


@pytest.mark.parametrize(("kind", "capacity", "retained", "overflow", "receipt"), [
    ("empty", 1, 1, 0, "standard"),
    ("one", 2, 2, 0, "standard"),
    ("two", 3, 3, 0, "standard"),
    ("two", 2, 2, 1, "standard"),
    ("empty", 1, 1, 0, "multi-item"),
    ("empty", 1, 1, 0, "missing"),
    ("empty", 1, 1, 0, "unresolved"),
])
def test_genuine_graph_identity_missingness_and_dispatch(kind, capacity, retained, overflow, receipt):
    with actual(kind, capacity, receipt) as (parent, ledgers, op):
        before = (op.usage(), tuple(item.usage() for item in ledgers[1:]), ledgers[0].division_calls)
        with scope() as budget:
            selected = inspect(parent)
            usage = budget.usage()
        after = (op.usage(), tuple(item.usage() for item in ledgers[1:]), ledgers[0].division_calls)
    legacy = inspect(parent)
    assert selected == legacy
    assert selected._primitive_observation == legacy._primitive_observation
    assert selected.operand_audit is parent
    assert len(selected.candidate_observations) == retained
    assert len(parent.overflow_audit_records) == overflow
    assert usage["max_parent_replays"] == 2 + 3 * retained
    assert usage["max_candidate_audit_replays"] == 3 * retained
    assert usage["max_shared_candidate_replays"] == 3 * retained
    assert usage["max_slot_tuples"] == 5 * retained
    assert usage["max_slots"] == 35 * retained
    assert usage["max_slot_validations"] == 56 * retained
    assert after[0]["max_upstream_replays"] - before[0]["max_upstream_replays"] == 2 + 3 * retained
    assert before[1] != after[1]
    if kind != "empty":
        assert all(later != earlier for earlier, later in zip(before[1], after[1], strict=True))
        assert after[2] > before[2]
    totals = []
    for observation, audit in zip(selected.candidate_observations, parent.candidate_audits, strict=True):
        assert observation.operand_audit is parent
        assert observation.candidate_audit is audit
        assert observation.candidate is audit.candidate
        assert observation.candidate_audit.target_field is parent.hard_constraint_input.method_ready_field.original_b2_field
        assert tuple(slot.slot for slot in observation.slots) == FEATURE_SLOT_ORDER
        counts = [len(slot.facts) for slot in observation.slots]
        token_count = len(parent.hard_constraint_input.method_ready_field.source_tokens)
        row_count = len(audit.item_rows)
        assert counts == [2 * token_count + 1, 4, token_count + len(audit.candidate.provenance) + 3,
                          token_count + 3, 3, 4 * row_count + 3, 5]
        totals.append(sum(counts))
        facts = [fact for slot in observation.slots for fact in slot.facts]
        assert {Presence.PRESENT, Presence.UNDETERMINED_WITHOUT_POLICY,
                Presence.NOT_BOUND_BY_INPUT_CONTRACT} <= {fact.presence for fact in facts}
        if receipt in ("missing", "unresolved"):
            wanted = {"missing": "MISSING", "unresolved": "UNRESOLVED"}[receipt]
            assert any(fact.presence is Presence.ABSENT_IN_STORED_GRAPH and wanted in fact.raw_texts
                       for fact in facts)
        if receipt == "multi-item":
            assert row_count == 2
            assert audit.substitution_position.item_row is audit.item_rows[0].b2_row
    assert selected.candidate_observations[0].candidate is parent.hard_constraint_input.candidates[0]
    assert usage["max_constructed_facts"] == 5 * sum(totals)
    assert usage["max_fact_validations"] == 13 * sum(totals)
    assert usage["max_primitive_tuples"] == 1 + 16 * retained + sum(totals)


@pytest.mark.parametrize(("limit", "allowance"), [
    ("max_format_work", 3023), ("max_fingerprint_chars", 37), ("max_fingerprint_bytes", 37),
])
@pytest.mark.parametrize("delta", [-1, 0])
def test_formatting_oracle_and_real_repr_sentinel(limit, allowance, delta):
    with upstream.numeric_only(), scope(**{limit: allowance + delta}) as budget, \
         patch.object(readiness, "repr", create=True, wraps=repr) as format_value:
        if delta < 0:
            with refuse(limit):
                readiness._number_fingerprint(-0.0)
            format_value.assert_not_called()
            assert budget.state == "FAILED"
            with pytest.raises(meter.FeatureReadinessReplayErrorV1):
                readiness._number_fingerprint(0)
        else:
            assert readiness._number_fingerprint(-0.0) == ("builtins", "float", "-0.0")
            format_value.assert_called_once_with(-0.0)
            assert budget.usage()[limit] == allowance


@pytest.mark.parametrize(("value", "code"), [(True, Code.UNSUPPORTED_NUMBER), (object(), Code.UNSUPPORTED_NUMBER),
                                            (float("inf"), Code.NONFINITE_NUMBER)])
def test_malformed_numbers_stop_before_repr(value, code):
    with upstream.numeric_only(), scope(), patch.object(readiness, "repr", create=True) as formatter:
        with pytest.raises(meter.FeatureReadinessReplayErrorV1, check=lambda exc: exc.code is code):
            readiness._number_fingerprint(value)
        formatter.assert_not_called()


def test_hostile_subclass_and_integer_width():
    class Hostile(int):
        def __repr__(self):
            pytest.fail("Dispatched caller-controlled repr")

    with upstream.numeric_only(), scope(), pytest.raises(meter.FeatureReadinessReplayErrorV1,
                                                         check=lambda exc: exc.code is Code.UNSUPPORTED_NUMBER):
        readiness._number_fingerprint(Hostile(7))
    with upstream.numeric_only(), scope(max_int_bits=8), refuse("max_int_bits"):
        readiness._number_fingerprint(256)
    with upstream.numeric_only(), scope(max_int_bits=8):
        assert readiness._number_fingerprint(-255) == ("builtins", "int", "-255")


@pytest.mark.parametrize("delta", [-1, 0])
def test_first_occurrence_dedup_reserves_all_ten_pairs(delta):
    with upstream.numeric_only(), scope(max_reference_pairs=10 + delta), \
         patch.object(meter, "_deduplicate", wraps=meter._deduplicate) as deduplicate:
        if delta < 0:
            with refuse("max_reference_pairs"):
                readiness._refs("β", "α", "β", None, "α")
            deduplicate.assert_not_called()
        else:
            assert readiness._refs("β", "α", "β", None, "α") == ("β", "α")
            deduplicate.assert_called_once()


@pytest.mark.parametrize(("limit", "count"), [
    ("max_tokens", 1), ("max_polygon_points", 4), ("max_coordinates", 8), ("max_slots", 7),
])
@pytest.mark.parametrize("delta", [-1, 0])
def test_slot_preflight_precedes_first_fact(limit, count, delta):
    with actual() as (parent, _, _):
        # The standard store-name fixture binds one quadrilateral.
        assert len(parent.hard_constraint_input.method_ready_field.source_tokens) == 1
        allowance = count + delta
        with scope(**{limit: max(1, allowance)}) as budget, \
             patch.object(readiness, "_token_literal", wraps=readiness._token_literal) as first:
            if allowance == 0:
                readiness._slot_observations(parent.candidate_audits[0], parent.hard_constraint_input)
                first.reset_mock()
            if delta < 0:
                with refuse(limit):
                    readiness._slot_observations(parent.candidate_audits[0], parent.hard_constraint_input)
                first.assert_not_called()
            else:
                assert len(readiness._slot_observations(parent.candidate_audits[0], parent.hard_constraint_input)) == 7
                assert budget.usage()[limit] == count


@pytest.mark.parametrize("delta", [-1, 0])
def test_fact_construction_reservation(delta):
    with upstream.numeric_only(), scope(max_constructed_facts=2 + delta) as budget:
        readiness._present(Kind.CANDIDATE_VALUE, texts=("first",))
        cls = readiness.InputFactObservationV0
        with patch.object(cls, "__init__", autospec=True, side_effect=cls.__init__) as make:
            if delta < 0:
                with refuse("max_constructed_facts"):
                    readiness._present(Kind.CANDIDATE_VALUE, texts=("second",))
                make.assert_not_called()
            else:
                assert readiness._present(Kind.CANDIDATE_VALUE, texts=("second",)).raw_texts == ("second",)
                make.assert_called_once()
                assert budget.usage()["max_constructed_facts"] == 2


def facts(*refs):
    return tuple(readiness.InputFactObservationV0(Kind.OCR_TOKEN_LITERAL, Presence.PRESENT, (ref,))
                 for ref in refs)


@pytest.mark.parametrize("delta", [-1, 0])
def test_nested_identity_uniqueness_and_sentinel(delta):
    items = facts("a", "b", "c")
    with upstream.numeric_only(), scope(max_identity_pairs=3 + delta), \
         patch.object(meter, "_duplicate_fact_identity", wraps=meter._duplicate_fact_identity) as check:
        if delta < 0:
            with refuse("max_identity_pairs"):
                readiness.FeatureSlotInputObservationV0(FEATURE_SLOT_ORDER[0], items)
            check.assert_not_called()
        else:
            assert readiness.FeatureSlotInputObservationV0(FEATURE_SLOT_ORDER[0], items).facts is items
            check.assert_called_once_with(items)


@pytest.mark.parametrize("delta", [-1, 0])
def test_both_actual_comparison_operands_reserved_before_dispatch(delta):
    left, right = ("abc",), tuple(["abc"])
    assert left is not right
    # Each size-one tuple weighs 1 + 1 + (1 + 3) = 6.
    with upstream.numeric_only(), scope(max_comparison_work=24 + delta), \
         patch.object(meter, "_compare", wraps=meter._compare) as compare:
        if delta < 0:
            with refuse("max_comparison_work"):
                meter.different(left, right)
            compare.assert_not_called()
        else:
            assert not meter.different(left, right)
            compare.assert_called_once_with(left, right)


@pytest.mark.parametrize("delta", [-1, 0])
def test_primitive_tuple_boundary_precedes_builder(delta):
    with actual() as (parent, _, _):
        original = inspect(parent)
        # 1 root, 2 candidate tuples, 14 slot tuples and a tuple per fact.
        count = 17 + sum(len(slot.facts) for slot in original.candidate_observations[0].slots)
        with scope(max_primitive_tuples=count + delta), \
             patch.object(readiness, "tuple", create=True, wraps=tuple) as build:
            if delta < 0:
                with refuse("max_primitive_tuples"):
                    readiness._primitive_payload(original.candidate_observations)
                build.assert_not_called()
            else:
                assert readiness._primitive_payload(original.candidate_observations) == original._primitive_observation
                assert build.call_count == 9


@pytest.mark.parametrize("delta", [-1, 0])
def test_direct_result_uses_actual_parent_exact_three_times(delta):
    with actual() as (parent, _, _):
        original = inspect(parent)
        real = type(parent).__post_init__
        with scope(max_parent_replays=3 + delta) as budget, \
             patch.object(type(parent), "__post_init__", autospec=True, side_effect=real) as dispatch:
            if delta < 0:
                with refuse("max_parent_replays"):
                    original.__post_init__()
                assert budget.state == "FAILED"
            else:
                original.__post_init__()
                assert budget.usage()["max_slot_tuples"] == 3
                assert budget.usage()["max_slot_validations"] == 35
                assert budget.usage()["max_fact_validations"] == 8 * sum(
                    len(slot.facts) for slot in original.candidate_observations[0].slots
                )
            assert [call.args[0] is parent for call in dispatch.call_args_list] == [True] * (3 + delta)


@pytest.mark.parametrize("defect", ["parent", "audit", "candidate", "order", "duplicate", "cycle", "source", "stored"])
def test_invalid_actual_graph_and_snapshot_fail_closed(defect):
    with actual() as (parent, _, _):
        original = inspect(parent)
        observation = original.candidate_observations[0]
        if defect == "parent":
            object.__setattr__(original, "operand_audit", copy(parent))
        elif defect == "audit":
            object.__setattr__(observation, "candidate_audit", copy(observation.candidate_audit))
        elif defect == "candidate":
            object.__setattr__(observation, "candidate", copy(observation.candidate))
        elif defect == "order":
            object.__setattr__(observation, "slots", observation.slots[::-1])
        elif defect == "duplicate":
            slot = observation.slots[0]
            object.__setattr__(slot, "facts", (*slot.facts, slot.facts[0]))
        elif defect == "cycle":
            fact = observation.slots[0].facts[0]
            object.__setattr__(fact, "raw_texts", (fact,))
        elif defect == "source":
            token = parent.hard_constraint_input.method_ready_field.source_tokens[0]
            object.__setattr__(token, "original_text", "late replacement")
        else:
            object.__setattr__(original, "_primitive_observation", (("late replacement",),))
        with scope() as budget:
            with pytest.raises((readiness.FeatureInputReadinessIntegrityError, ValueError,
                                meter.FeatureReadinessReplayErrorV1)):
                original.__post_init__()
            assert budget.state == "FAILED"
            with pytest.raises(meter.FeatureReadinessReplayErrorV1, check=lambda exc: exc.code is Code.INVALID_SCOPE):
                inspect(parent)


def test_detached_value_equal_slots_are_revalidated_by_content():
    with actual() as (parent, _, _):
        original = inspect(parent)
        observation = original.candidate_observations[0]
        object.__setattr__(observation, "slots", tuple(copy(slot) for slot in observation.slots))
        with scope():
            original.__post_init__()


def test_unicode_and_raw_numeric_literals_and_text_refusal():
    polygon = tuple(b2.Point(x, y) for x, y in ((-0.0, 0), (2, 0.0), (1.5, 3)))
    token = b2.OcrSourceToken("r", "t", "冷凍é😀" * 128, polygon, -0.125)
    with upstream.numeric_only(), scope():
        observed = readiness._token_confidence(token)
        assert observed.raw_number_fingerprints == (("builtins", "float", "-0.125"),)
        assert readiness._token_literal(token, Kind.OCR_TOKEN_LITERAL).raw_texts == (token.original_text,)
        assert readiness._token_confidence(replace(token, raw_confidence=None)).presence is Presence.ABSENT_IN_STORED_GRAPH
    with upstream.numeric_only(), scope(max_text_codepoints=511), refuse("max_text_codepoints"):
        readiness._token_literal(token, Kind.OCR_TOKEN_LITERAL)


def test_selection_lifetime_thread_task_and_nested_refusal():
    with pytest.raises(meter.FeatureReadinessReplayErrorV1,
                       check=lambda exc: exc.code is Code.OPERAND_SCOPE_REQUIRED), scope():
        pytest.fail("FR01 entered without OP01")

    async def exercise():
        with upstream.numeric_only(), scope() as budget:
            with pytest.raises(meter.FeatureReadinessReplayErrorV1), scope():
                pytest.fail("Nested FR01 was accepted")
            with ThreadPoolExecutor(1) as pool:
                child = pool.submit(copy_context().run, readiness._refs, "p")
                with pytest.raises(meter.FeatureReadinessReplayErrorV1,
                                   check=lambda exc: exc.code is Code.FOREIGN_SCOPE):
                    child.result()

            async def foreign():
                return readiness._refs("p")

            with pytest.raises(meter.FeatureReadinessReplayErrorV1,
                               check=lambda exc: exc.code is Code.FOREIGN_SCOPE):
                await asyncio.create_task(foreign())
            detached = budget.usage()
            readiness._refs("p")
            assert detached["max_reference_items"] == 0
        with upstream.numeric_only(), pytest.raises(meter.FeatureReadinessReplayErrorV1), budget:
            pytest.fail("Closed FR01 was accepted again")

    asyncio.run(exercise())


def test_upstream_op01_refusal_aborts_fr01_before_readiness_construction():
    with actual(op_limits={"max_upstream_replays": 2}) as (parent, _, op):
        assert op.usage()["max_upstream_replays"] == 2
        with scope() as budget, patch.object(readiness, "_slot_observations") as slots:
            with upstream.expect(upstream.Code.RESOURCE_LIMIT, "max_upstream_replays"):
                inspect(parent)
            slots.assert_not_called()
            assert budget.state == "FAILED"


def test_public_reentry_aborts_before_second_parent_dispatch():
    with actual() as (parent, _, _), scope() as budget, \
         patch.object(meter, "replay_parent", side_effect=inspect) as replay:
        with pytest.raises(meter.FeatureReadinessReplayErrorV1,
                           check=lambda exc: exc.code is Code.INVALID_SCOPE):
            inspect(parent)
        replay.assert_called_once_with(parent)
        assert budget.state == "FAILED"
        assert budget.usage()["max_parent_replays"] == 0


@pytest.mark.parametrize("confidence", [None, 0.125, -0.0])
def test_genuine_source_numeric_literal_and_token_identity(confidence):
    class Receipt(_SyntheticCandidateFixture):
        def evidence(self):
            source = super().evidence()
            store, *other = source.tokens
            return replace(source, tokens=(replace(store, raw_confidence=confidence), *other))

    case = upstream.fixtures.ProposedHardConstraintOperandTests()
    case.setUp()
    ranking = case.ranking(fixture=Receipt("fr01-source-literal"), field_name=b2.ReceiptFieldName.STORE_NAME)
    fn = upstream.fn_tests
    with fn.rank_tests.selected(), fn.limit_tests.scope(), fn.scope(), upstream.hc_tests.scope():
        final = case.finalize(fn.limit_tests.rank_in_owner(ranking), 1)
        with upstream.scope():
            audit = upstream.audit(upstream.hc_tests.prepare(final))
            with scope():
                observation = inspect(audit).candidate_observations[0]
    raw_token = audit.hard_constraint_input.method_ready_field.source_tokens[0]
    assert raw_token is audit.hard_constraint_input.source_evidence.tokens[0]
    facts = observation.slots[0].facts
    stored = next(fact for fact in facts if fact.kind is Kind.OCR_TOKEN_CONFIDENCE)
    assert stored.source_references == (raw_token.token_id,)
    expected = () if confidence is None else (("builtins", "float", repr(confidence)),)
    assert stored.raw_number_fingerprints == expected
    assert stored.presence is (Presence.ABSENT_IN_STORED_GRAPH if confidence is None else Presence.PRESENT)

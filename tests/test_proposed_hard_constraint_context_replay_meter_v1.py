"""Independent synthetic site oracles for hard-constraint context replay."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from copy import copy
from dataclasses import replace
from unittest.mock import patch

import pytest

from pipeline import contracts as b2
from pipeline.proposed import hard_constraint_context as context
from pipeline.proposed import hard_constraint_context_replay_meter_v1 as replay
from pipeline.proposed.contracts import CandidateRecordV1, to_deterministic_json
import test_proposed_finalization_replay_meter_v1 as finalization_tests


Code = replay.HardConstraintContextReplayCodeV1


def profile(**overrides):
    return replay.HardConstraintContextReplayProfileV1(**(dict(
        max_int_bits=64, max_text_codepoints=4096, max_depth=32, max_tuple_arity=128,
        max_population=128, max_candidate_occurrences=4096, max_upstream_replays=128,
        max_scan_items=100_000, max_receipt_rows=1024, max_receipt_fields=10_000,
        max_receipt_tokens=10_000, max_polygon_points=20_000,
        max_receipt_token_rebuilds=10_000, max_lookup_pairs=10_000_000,
        max_validations=10_000, max_shared_validations=4096,
        max_provenance_validations=4096, max_member_occurrences=100_000,
        max_set_probes=10_000_000, max_uniqueness_pairs=100_000,
        max_occurrences=1_000_000, max_comparison_work=75_000_000,
        max_records=4096, max_temporary_slots=20_000_000, max_work_units=150_000_000,
    ) | overrides))


def scope(**overrides):
    return replay.HardConstraintContextReplayScopeV1(profile=profile(**overrides))


def expect(code, limit=None):
    return pytest.raises(replay.HardConstraintContextReplayErrorV1,
                         check=lambda exc: exc.code is code and exc.limit == limit)


@contextmanager
def prepared(kind="two", capacity=2):
    with finalization_tests.prepared(kind, capacity) as (limited, upstream):
        with finalization_tests.scope() as fn:
            yield finalization_tests.materialize(limited), (*upstream, fn)


@contextmanager
def selected(kind="two", capacity=2, **overrides):
    with prepared(kind, capacity) as (parent, upstream):
        with scope(**overrides) as meter:
            yield parent, upstream, meter


def prepare(parent):
    return context.prepare_hard_constraint_inputs(finalization_result=parent)


@pytest.mark.parametrize("kind,capacity,retained,overflow", [
    ("empty", 1, 0, 0), ("one", 2, 1, 0), ("two", 3, 2, 0), ("two", 2, 1, 1),
    ("three", 1, 0, 3), ("overflow-blocked", 2, 1, 0),
])
def test_reconstructs_exact_references_and_charges_all_ledgers(kind, capacity, retained, overflow):
    case, original = finalization_tests.upstream_parent(kind)
    legacy = prepare(finalization_tests.materialize(case.limit(original, capacity)))
    with selected(kind, capacity) as (parent, (owner, ids, pv, rank, lm, fn), meter):
        before = (owner.division_calls, ids.usage(), pv.usage(), rank.usage(), lm.usage(), fn.usage())
        current = prepare(parent)
        assert current == legacy
        assert to_deterministic_json(current.candidates) == to_deterministic_json(legacy.candidates)
        assert current.candidates[0] is parent.original_candidate
        assert len(current.candidates) == 1 + retained
        assert len(current.overflow_audit_records) == overflow
        assert current.overflow_audit_records is parent.overflow_records
        assert all(a is b for a, b in zip(current.candidates[1:], parent.retained_records, strict=True))
        generation = context._upstream_generation(parent)
        assert current.method_ready_field is generation.original.method_ready_field
        assert current.adapter_result is generation.adapter_result
        assert current.stored_gate is current.source_evidence.gate_result
        assert current.theta_a_ref is parent.limiting_configuration.theta_a_ref
        for token in current.source_tokens:
            assert any(token is source for source in current.source_evidence.tokens)
        assert meter.usage()["max_upstream_replays"] == 2
        assert meter.usage()["max_shared_validations"] == 2 * (1 + retained)
        assert meter.usage()["max_provenance_validations"] == 2
        rows = len(current.receipt_output.items)
        tokens = len(current.source_evidence.tokens)
        assert rows > 0
        fields = 3 + 4 * rows
        assert meter.usage()["max_validations"] == 2 * (10 + rows + tokens + fields + retained)
        assert meter.usage()["max_receipt_rows"] == 2 * rows
        assert meter.usage()["max_receipt_fields"] == 2 * fields
        assert fn.usage()["max_upstream_replays"] == before[5]["max_upstream_replays"] + 2
        assert lm.usage()["max_upstream_replays"] == before[4]["max_upstream_replays"] + 2
        assert ids.usage()["max_hash_calls"] > before[1]["max_hash_calls"]
        if kind != "empty":
            assert owner.division_calls > before[0]
            assert pv.usage()["max_groups"] > before[2]["max_groups"]
            assert rank.usage()["max_divisions"] > before[3]["max_divisions"]
        current.__post_init__()
        assert meter.usage()["max_upstream_replays"] == 3


def _receipt():
    case, ranked = finalization_tests.upstream_parent("empty")
    parent = finalization_tests.materialize(case.limit(ranked, 1))
    return prepare(parent).receipt_output


@pytest.mark.parametrize("limit", [2, 3, 4])
def test_three_receipt_fields_require_prevalidation_budget(limit):
    output = replace(_receipt(), items=())
    validated = b2.ReceiptOutput.__post_init__
    with selected("empty", max_receipt_fields=limit) as (_, _, meter):
        calls = []

        def observe(actual):
            calls.append(actual)
            validated(actual)

        with patch.object(b2.ReceiptOutput, "__post_init__", observe):
            if limit == 2:
                with expect(Code.RESOURCE_LIMIT, "max_receipt_fields"):
                    replay.validate_receipt(output)
                assert not calls
            else:
                replay.validate_receipt(output)
                assert len(calls) == 1 and calls[0] is output
                assert meter.usage()["max_receipt_fields"] == 3


def _two_reference_receipt():
    output = _receipt()
    token = copy(output.source_evidence.tokens[0])
    second = replace(token, token_id="synthetic-second")
    field = replace(output.store_name, source_token_ids=(token.token_id, second.token_id))
    return replace(output, store_name=field, purchase_date=replace(
        output.purchase_date, status=b2.FieldStatus.MISSING, value=None, confidence=None,
        source_token_ids=(), unresolved_reason="Synthetic absence.",
    ), receipt_total=replace(output.receipt_total, status=b2.FieldStatus.MISSING, value=None,
                             confidence=None, source_token_ids=(), unresolved_reason="Synthetic absence."),
        items=(), source_evidence=replace(output.source_evidence, tokens=(token, second)))


@pytest.mark.parametrize("key,needed", [
    ("max_receipt_tokens", 2), ("max_receipt_token_rebuilds", 2),
    ("max_polygon_points", 8), ("max_set_probes", 231),
])
@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_receipt_token_rebuilds_and_validator_sentinel(key, needed, delta):
    output = _two_reference_receipt()
    # Three field-ID inserts, two two-key frozensets, two lookups, and a
    # two-key worst-case unknown set. Each uses 21 probes per key.
    validate = b2.ReceiptOutput.__post_init__
    seen = []

    def observe(actual):
        seen.append(actual)
        return validate(actual)

    with selected("empty", **{key: needed + delta}) as (_, _, meter):
        with patch.object(b2.ReceiptOutput, "__post_init__", observe):
            if delta < 0:
                with expect(Code.RESOURCE_LIMIT, key):
                    replay.validate_receipt(output)
            else:
                replay.validate_receipt(output)
                assert meter.usage()[key] == needed
        assert len(seen) == int(delta >= 0)


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_receipt_rows_preflight_precedes_second_helper_dispatch(limit):
    with selected("empty", max_receipt_rows=limit) as (parent, _, meter):
        run = context._revalidate_stored_receipt
        with patch.object(context, "_revalidate_stored_receipt", wraps=run) as dispatch:
            if limit == 1:
                with expect(Code.RESOURCE_LIMIT, "max_receipt_rows"):
                    prepare(parent)
            else:
                prepare(parent)
        assert dispatch.call_count == min(limit, 2)
        assert meter.usage()["max_receipt_rows"] == min(limit, 2)


@pytest.mark.parametrize("budget", [17, 18, 19])
def test_flatten_prepares_slots_before_accessing_item_field_tuple(budget):
    output = _receipt()
    assert len(output.items) == 1
    original = b2.ReceiptItemRow.fields
    accessed = []

    def fields(row):
        accessed.append(row)
        return original.fget(row)

    # Seven list slots, seven output tuple slots, four transient row slots.
    with selected("empty", max_temporary_slots=budget) as (_, _, meter):
        with patch.object(b2.ReceiptItemRow, "fields", property(fields)):
            if budget == 17:
                with expect(Code.RESOURCE_LIMIT, "max_temporary_slots"):
                    context._receipt_fields(output)
            else:
                flattened = context._receipt_fields(output)
                assert len(flattened) == 7
                assert flattened[2] is output.items[0].description
                assert meter.usage()["max_temporary_slots"] == 18
        assert len(accessed) == int(budget >= 18)


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_adapter_set_reservation_precedes_validator(budget):
    with selected("empty", max_set_probes=budget) as (parent, _, meter):
        adapter = context._upstream_generation(parent).adapter_result
        method = adapter.method_ready_fields[0]
        limited = replace(adapter, method_ready_fields=(method,), excluded_b2_field_ids=(), b3_seeds=())
        # One insert in each of the two method field-ID sets.
        validate = type(adapter).__post_init__
        calls = []

        def observe(actual):
            calls.append(actual)
            validate(actual)

        with patch.object(type(adapter), "__post_init__", observe):
            if budget == 1:
                with expect(Code.RESOURCE_LIMIT, "max_set_probes"):
                    replay.validate_adapter(limited)
            else:
                replay.validate_adapter(limited)
                assert meter.usage()["max_set_probes"] == 2
        assert len(calls) == int(budget >= 2)


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_two_actual_gate_operands_reserved_before_structural_equality(delta):
    left = b2.SourceEvidenceGateResult("g", "r", b2.SourceEvidenceDecision.SUFFICIENT, ("ok",))
    right = copy(left)
    # One record, two 1-character keys, the 10-character enum, one tuple,
    # and one 2-character reason. Both distinct operands weigh 20 each.
    weight = 1 + 2 + 2 + 11 + 1 + 3
    with selected("empty", max_comparison_work=2 * weight + delta) as (_, _, meter):
        compare = type(left).__eq__
        calls = []

        def observe(a, b):
            calls.append((a, b))
            return compare(a, b)

        with patch.object(type(left), "__eq__", observe):
            if delta < 0:
                with expect(Code.RESOURCE_LIMIT, "max_comparison_work"):
                    replay.equal(left, right)
                assert not calls
            else:
                assert replay.equal(left, right)
                assert len(calls) == 1 and calls[0][0] is left and calls[0][1] is right
                assert meter.usage()["max_comparison_work"] == 2 * weight


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_before_upstream_replay(limit):
    with selected("empty", max_upstream_replays=limit) as (parent, _, meter):
        validate = type(parent).__post_init__
        seen = []

        def observe(actual):
            if actual is parent:
                seen.append(actual)
            return validate(actual)

        with patch.object(type(parent), "__post_init__", observe):
            if limit == 1:
                with expect(Code.RESOURCE_LIMIT, "max_upstream_replays"):
                    prepare(parent)
                with expect(Code.SCOPE_CLOSED):
                    prepare(parent)
            else:
                prepare(parent)
        assert len(seen) == meter.usage()["max_upstream_replays"] == min(limit, 2)


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_direct_c0_and_retained_shared_validator_allowances(budget):
    with selected("one", max_shared_validations=budget) as (parent, _, meter):
        validate = CandidateRecordV1.__post_init__
        seen = []

        def observe(record):
            # Upstream revalidation may also run genuine shared validators.
            # Observe only HC01 sites through its separately reserved counter.
            count = meter.usage()["max_shared_validations"]
            if count > len(seen):
                seen.append(record)
            return validate(record)

        with patch.object(CandidateRecordV1, "__post_init__", observe):
            if budget == 1:
                with expect(Code.RESOURCE_LIMIT, "max_shared_validations"):
                    context._expected_context(parent)
            else:
                context._expected_context(parent)
        assert len(seen) == min(budget, 2)
        assert seen[0] is parent.original_candidate
        if budget >= 2:
            assert seen[1] is parent.retained_records[0]


@pytest.mark.parametrize("kind,reason", [
    ("blocked", "RANKING_UNAVAILABLE"),
    ("selected-blocked", "RETAINED_PROVENANCE_BLOCKED"),
])
def test_valid_unavailable_prefix_dispatches_no_direct_receipt(kind, reason):
    with selected(kind) as (parent, _, meter):
        with patch.object(context, "_revalidate_stored_receipt") as receipt:
            with pytest.raises(context.HardConstraintInputUnavailableError) as error:
                prepare(parent)
            assert error.value.reason.value == reason
            receipt.assert_not_called()
        assert meter.usage()["max_upstream_replays"] == 1
        assert meter.usage()["max_validations"] == 0


@pytest.mark.parametrize("defect", [
    "c0", "method", "adapter", "missing", "overflow", "theta", "gate",
    "image", "receipt", "wrong-collection", "duplicate-token", "unknown-field",
])
def test_selected_reconstruction_rejects_detached_or_inconsistent_source(defect):
    with selected() as (parent, _, meter):
        result = prepare(parent)
        method, evidence = result.method_ready_field, result.source_evidence
        if defect == "c0":
            object.__setattr__(result, "candidates", (copy(result.candidates[0]), *result.candidates[1:]))
        elif defect == "method":
            object.__setattr__(result, "method_ready_field", copy(method))
        elif defect == "adapter":
            object.__setattr__(result, "adapter_result", copy(result.adapter_result))
        elif defect == "missing":
            object.__setattr__(result, "candidates", result.candidates[:1])
        elif defect == "overflow":
            object.__setattr__(result, "candidates", (result.candidates[0], result.overflow_audit_records[0]))
        elif defect == "theta":
            config = parent.limiting_configuration
            object.__setattr__(config, "theta_a_ref", replace(config.theta_a_ref, configuration_id="stale"))
        elif defect == "gate":
            object.__setattr__(evidence, "gate_result", replace(evidence.gate_result, gate_result_id="substitute"))
        elif defect in ("image", "receipt"):
            object.__setattr__(evidence, defect + "_id", "different-synthetic")
        elif defect == "wrong-collection":
            object.__setattr__(result.receipt_output, "items", list(result.receipt_output.items))
        elif defect == "duplicate-token":
            object.__setattr__(evidence, "tokens", (*evidence.tokens, evidence.tokens[0]))
        else:
            output = result.receipt_output
            object.__setattr__(output, "store_name", replace(output.store_name, field_id="unrelated"))
        expected = replay.HardConstraintContextReplayErrorV1 if defect == "wrong-collection" else context.HardConstraintInputIntegrityError
        with pytest.raises(expected):
            result.__post_init__()
        assert meter.state == "FAILED"


def test_detached_equal_actual_finalization_parent_is_dispatched():
    with selected("empty") as (parent, _, meter):
        result = prepare(parent)
        detached = copy(parent)
        object.__setattr__(result, "finalization_result", detached)
        seen = []
        validate = type(parent).__post_init__

        def observe(actual):
            seen.append(actual)
            return validate(actual)

        with patch.object(type(parent), "__post_init__", observe):
            result.__post_init__()
        assert len(seen) == 1 and seen[0] is detached
        assert meter.usage()["max_upstream_replays"] == 3


@pytest.mark.parametrize("numeric", [object(), 1 << 64, float("inf")])
def test_bad_source_numeric_is_refused_before_token_validator(numeric):
    token = copy(_receipt().source_evidence.tokens[0])
    object.__setattr__(token, "raw_confidence", numeric)
    with selected("empty"):
        with patch.object(b2.OcrSourceToken, "__post_init__") as validate:
            code = Code.RESOURCE_LIMIT if type(numeric) is int else Code.INVALID_SHAPE
            limit = "max_int_bits" if type(numeric) is int else None
            with expect(code, limit):
                replay.validate_plain(token, b2.OcrSourceToken)
            validate.assert_not_called()


def test_foreign_thread_task_and_scope_reuse():
    orphan = scope()
    with expect(Code.FINALIZATION_SCOPE_REQUIRED):
        with orphan:
            pytest.fail("Missing FN01 dependency")
    with expect(Code.INVALID_SCOPE):
        with orphan:
            pytest.fail("Failed scope reentered")

    async def exercise():
        with selected("empty") as (parent, _, meter):
            def foreign():
                with expect(Code.FOREIGN_SCOPE):
                    prepare(parent)

            async def other_task():
                foreign()

            await asyncio.create_task(other_task())
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(copy_context().run, foreign).result()
            snapshot = meter.usage()
            snapshot["max_upstream_replays"] = 99
            assert meter.usage()["max_upstream_replays"] == 0
            with expect(Code.INVALID_SCOPE):
                with scope():
                    pytest.fail("Nested scope entered")
            prepare(parent)
        with expect(Code.INVALID_SCOPE):
            with meter:
                pytest.fail("Closed scope reentered")

    asyncio.run(exercise())

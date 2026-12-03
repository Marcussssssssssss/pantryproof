"""Synthetic source-fingerprint oracles and complete OP01 replay checks."""

import asyncio
import builtins
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from copy import copy
from dataclasses import replace
from unittest.mock import patch

import pytest

from pipeline import contracts as b2
from pipeline.proposed import hard_constraint_operands as operands
from pipeline.proposed import hard_constraint_operand_replay_meter_v1 as replay
from pipeline.proposed.contracts import to_deterministic_json
import test_proposed_finalization_replay_meter_v1 as fn_tests
import test_proposed_hard_constraint_context_replay_meter_v1 as hc_tests
import test_proposed_hard_constraint_operands as fixtures


Code = replay.HardConstraintOperandReplayCodeV1


def profile(**overrides):
    return replay.HardConstraintOperandReplayProfileV1(**(dict(
        max_int_bits=64, max_numeric_int_bits=64, max_text_codepoints=4096,
        max_depth=32, max_tuple_arity=128, max_population=128,
        max_candidate_occurrences=4096, max_upstream_replays=64, max_scan_items=100_000,
        max_receipt_rows=1024, max_receipt_fields=10_000, max_receipt_tokens=10_000,
        max_polygon_points=20_000, max_field_observations=10_000,
        max_token_observations=10_000, max_fingerprints=20_000,
        max_fingerprint_chars=1_000_000, max_fingerprint_bytes=1_000_000,
        max_format_work=80_000_000, max_validations=10_000, max_operand_validations=10_000,
        max_shared_validations=4096, max_member_occurrences=100_000,
        max_set_probes=10_000_000, max_uniqueness_pairs=100_000,
        max_occurrences=1_000_000, max_comparison_work=75_000_000,
        max_records=4096, max_temporary_slots=20_000_000, max_work_units=150_000_000,
    ) | overrides))


def scope(**overrides):
    return replay.HardConstraintOperandReplayScopeV1(profile=profile(**overrides))


def expect(code, limit=None):
    return pytest.raises(replay.HardConstraintOperandReplayErrorV1,
                         check=lambda exc: exc.code is code and exc.limit == limit)


@contextmanager
def numeric_only(**overrides):
    with fn_tests.rank_tests.selected(), fn_tests.limit_tests.scope(), fn_tests.scope(), hc_tests.scope():
        with scope(**overrides) as meter:
            yield meter


def audit(parent):
    return operands.audit_hard_constraint_operands(hard_constraint_input=parent)


@contextmanager
def prepared(kind="two", capacity=2, receipt="standard"):
    if receipt == "standard":
        with hc_tests.prepared(kind, capacity) as (final, upstream):
            with hc_tests.scope() as hc:
                yield hc_tests.prepare(final), (*upstream, hc)
        return
    case = fixtures.ProposedHardConstraintOperandTests()
    case.setUp()
    choices = {
        "multi-item": (case.multiple_rows_fixture, b2.ReceiptFieldName.ITEM_DESCRIPTION),
        "missing": (case.missing_unit_fixture, b2.ReceiptFieldName.STORE_NAME),
        "unresolved": (case.unresolved_fixture, b2.ReceiptFieldName.STORE_NAME),
        "missing-total": (case.missing_total_fixture, b2.ReceiptFieldName.STORE_NAME),
    }
    make_fixture, field = choices[receipt]
    ranking = case.ranking(fixture=make_fixture(), field_name=field)
    with fn_tests.rank_tests.selected() as upstream, fn_tests.limit_tests.scope() as lm:
        with fn_tests.scope() as fn, hc_tests.scope(
            max_set_probes=50_000_000, max_comparison_work=300_000_000,
            max_work_units=500_000_000,
        ) as hc:
            owned_ranking = fn_tests.limit_tests.rank_in_owner(ranking)
            final = case.finalize(owned_ranking, capacity)
            yield hc_tests.prepare(final), (*upstream, lm, fn, hc)


@pytest.mark.parametrize("value,expected", [
    (0.0, "0.0"), (-0.0, "-0.0"), (0.125, "0.125"), (5e-324, "5e-324"),
    (sys.float_info.min, "2.2250738585072014e-308"),
    (-sys.float_info.max, "-1.7976931348623157e+308"),
    (2**64 - 1, "18446744073709551615"),
    (-(2**64 - 1), "-18446744073709551615"), (0, "0"),
])
def test_exact_numbers_keep_original_fingerprint_characters_and_bytes(value, expected):
    legacy = operands._number_fingerprint(value)
    domain = type(value)
    with numeric_only() as meter:
        observed = operands._number_fingerprint(value)
        assert observed == legacy == ("builtins", domain.__name__, expected)
        assert tuple(part.encode("ascii") for part in observed) == tuple(part.encode("ascii") for part in legacy)
        used = meter.usage()
        assert used["max_fingerprints"] == 1
        assert sum(len(part) for part in observed) <= used["max_fingerprint_chars"]
        assert used["max_fingerprint_chars"] == used["max_fingerprint_bytes"]


@pytest.mark.parametrize("key,exact", [
    ("max_fingerprint_chars", 37), ("max_fingerprint_bytes", 37),
    ("max_temporary_slots", 40), ("max_comparison_work", 82),
    ("max_format_work", 3023), ("max_work_units", 3145),
])
@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_independent_float_reservation_before_actual_repr(key, exact, delta):
    # "builtins" + "float" + sign, 17 digits, dot, e, exponent sign, 3 digits.
    # Add the three tuple slots and a prepaid comparison of both full tuples.
    with numeric_only(**{key: exact + delta}) as meter:
        with patch.object(operands, "repr", wraps=builtins.repr, create=True) as formatter:
            if delta < 0:
                with expect(Code.RESOURCE_LIMIT, key):
                    operands._number_fingerprint(-sys.float_info.max)
                formatter.assert_not_called()
                assert meter.usage()["max_fingerprints"] == 0
                assert meter.state == "FAILED"
                with expect(Code.SCOPE_CLOSED):
                    operands._number_fingerprint(0)
                formatter.assert_not_called()
            else:
                assert operands._number_fingerprint(-sys.float_info.max)[-1] == "-1.7976931348623157e+308"
                formatter.assert_called_once_with(-sys.float_info.max)
                assert meter.usage()[key] == exact


@pytest.mark.parametrize("width", [7, 8, 9])
def test_exact_integer_width_boundary_precedes_repr(width):
    with numeric_only(max_numeric_int_bits=width):
        with patch.object(operands, "repr", wraps=builtins.repr, create=True) as formatter:
            if width < 8:
                with expect(Code.RESOURCE_LIMIT, "max_numeric_int_bits"):
                    operands._number_fingerprint(-255)
                formatter.assert_not_called()
            else:
                assert operands._number_fingerprint(-255) == ("builtins", "int", "-255")
                formatter.assert_called_once_with(-255)


def test_oversized_int_and_nonfinite_float_refused_before_repr():
    for input_value, code, limit in (
        (2**64, Code.RESOURCE_LIMIT, "max_int_bits"),
        (float("inf"), Code.NONFINITE_NUMBER, None),
        (float("nan"), Code.NONFINITE_NUMBER, None),
    ):
        with numeric_only(), patch.object(operands, "repr", create=True) as formatter:
            with expect(code, limit):
                operands._number_fingerprint(input_value)
            formatter.assert_not_called()


def test_opaque_and_subclass_repr_can_only_execute_on_legacy_route():
    seen = []

    def record_repr(value):
        seen.append(type(value))
        return "synthetic-legacy"

    class Opaque:
        __repr__ = record_repr

    class FloatSubclass(float):
        __repr__ = record_repr

    class IntSubclass(int):
        __repr__ = record_repr

    values = (Opaque(), FloatSubclass(1.0), IntSubclass(1))
    for value in values:
        with numeric_only():
            with expect(Code.UNSUPPORTED_NUMBER):
                operands._number_fingerprint(value)
    assert seen == []
    for value in values:
        assert operands._number_fingerprint(value)[-1] == "synthetic-legacy"
    assert seen == [Opaque, FloatSubclass, IntSubclass]


@pytest.mark.parametrize("confidence,expected", [(None, None), (-0.0, "-0.0"), (0, "0")])
def test_structured_confidence_capture_is_raw_and_optional(confidence, expected):
    with prepared("empty") as (parent, _):
        raw = replace(parent.method_ready_field.original_b2_field, confidence=confidence)
        legacy = operands._StructuredFieldObservationV0.capture(raw)
        with scope() as meter:
            current = operands._StructuredFieldObservationV0.capture(raw)
        assert current == legacy
        assert current.confidence is confidence
        assert (current.confidence_fingerprint or (None,))[-1] == expected
        assert meter.usage()["max_field_observations"] == 1
        assert meter.usage()["max_fingerprints"] == int(confidence is not None)


def test_malformed_numeric_inside_actual_token_never_calls_repr():
    class Opaque:
        def __repr__(self):
            pytest.fail("Unadmitted representation executed")

    with prepared("empty") as (parent, _):
        token = copy(parent.source_evidence.tokens[0])
        object.__setattr__(token, "raw_confidence", Opaque())
        with scope() as meter, patch.object(operands, "repr", create=True) as formatter:
            with expect(Code.INVALID_SHAPE):
                operands._SourceTokenObservationV0.capture(token)
            formatter.assert_not_called()
        assert meter.usage()["max_token_observations"] == 0


@pytest.mark.parametrize("limit", [3, 4, 5])
def test_polygon_preflight_without_early_coordinate_repr(limit):
    with prepared("empty") as (parent, _):
        token = parent.source_evidence.tokens[0]
        assert len(token.polygon) == 4
        legacy = operands._SourceTokenObservationV0.capture(token)
        with scope(max_polygon_points=limit) as meter:
            with patch.object(operands, "repr", wraps=builtins.repr, create=True) as formatter:
                if limit < 4:
                    with expect(Code.RESOURCE_LIMIT, "max_polygon_points"):
                        operands._SourceTokenObservationV0.capture(token)
                    formatter.assert_not_called()
                else:
                    assert operands._SourceTokenObservationV0.capture(token) == legacy
                    assert formatter.call_count == 8 + int(token.raw_confidence is not None)
                    assert meter.usage()["max_polygon_points"] == 4


@pytest.mark.parametrize("budget", [7, 8, 9])
def test_row_build_preflight_precedes_field_tuple_property(budget):
    with prepared("empty") as (parent, _):
        row = parent.receipt_output.items[0]
        assert len(row.fields) == 4
        original = type(row).fields
        calls = []

        def observe(source):
            calls.append(source)
            return original.fget(source)

        # Four field references from the property and four operand slots.
        # A successful pair of reservations reaches the property. Later work
        # still needs its own prepaid slots before materializing any operand.
        with scope(max_temporary_slots=budget) as meter, patch.object(type(row), "fields", property(observe)):
            with patch.object(operands.OperandEvidenceV0, "__init__") as construct:
                with expect(Code.RESOURCE_LIMIT, "max_temporary_slots"):
                    operands._one_row_evidence(row)
                construct.assert_not_called()
            assert len(calls) == int(budget >= 8)
            assert meter.usage()["max_temporary_slots"] == (4 if budget == 7 else 8)


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_field_observation_constructor_stops_before_second_allocation(budget):
    with prepared("empty") as (parent, _):
        field = parent.method_ready_field.original_b2_field
        kind = operands._StructuredFieldObservationV0
        init = kind.__init__
        calls = []

        def observe(record, **values):
            calls.append(record)
            return init(record, **values)

        with scope(max_field_observations=budget) as meter, patch.object(kind, "__init__", observe):
            kind.capture(field)
            if budget == 1:
                with expect(Code.RESOURCE_LIMIT, "max_field_observations"):
                    kind.capture(field)
            else:
                kind.capture(field)
            assert len(calls) == meter.usage()["max_field_observations"] == min(budget, 2)


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_equal_fingerprint_operands_are_walked_before_generated_equality(delta):
    # Two integer-zero fingerprints contribute node weight four and
    # eight module, three type and one literal character each.
    raw = ("builtins", "int", "0")
    duplicate = tuple(list(raw))
    with numeric_only(max_comparison_work=32 + delta) as meter:
        assert duplicate is not raw
        if delta < 0:
            with expect(Code.RESOURCE_LIMIT, "max_comparison_work"):
                replay.equal(raw, duplicate)
            assert meter.usage()["max_comparison_work"] == 0
        else:
            assert replay.equal(raw, duplicate)
            assert meter.usage()["max_comparison_work"] == 32


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_observation_comparison_sentinel(delta):
    cls = operands._SourceTokenObservationV0
    left = cls("t", "r", "abc", (), None)
    right = copy(left)
    # One record and five child nodes, plus five total string characters.
    comparison = 2 * (1 + 5 + 5)
    with numeric_only(max_comparison_work=comparison + delta) as meter:
        original = cls.__eq__
        calls = []

        def compare(actual, other):
            calls.append((actual, other))
            return original(actual, other)

        with patch.object(cls, "__eq__", compare):
            if delta < 0:
                with expect(Code.RESOURCE_LIMIT, "max_comparison_work"):
                    replay.equal(left, right)
                assert not calls
            else:
                assert replay.equal(left, right)
                assert len(calls) == 1 and calls[0][0] is left and calls[0][1] is right
                assert meter.usage()["max_comparison_work"] == comparison


@pytest.mark.parametrize("kind,capacity,receipt", [
    ("empty", 1, "standard"), ("one", 2, "standard"), ("two", 3, "standard"),
    ("two", 2, "standard"), ("overflow-blocked", 2, "standard"),
    ("empty", 1, "multi-item"), ("empty", 1, "missing"),
    ("empty", 1, "unresolved"), ("empty", 1, "missing-total"),
])
def test_differential_repeated_capture_exact_references_and_all_ledgers(kind, capacity, receipt):
    with prepared(kind, capacity, receipt) as (parent, (owner, ids, pv, rank, lm, fn, hc)):
        legacy = audit(parent)
        before = owner.division_calls, ids.usage(), pv.usage(), rank.usage(), lm.usage(), fn.usage(), hc.usage()
        with scope() as meter:
            actual = audit(parent)
            assert actual == legacy
            assert actual._source_token_observations == legacy._source_token_observations
            assert actual.hard_constraint_input is parent
            assert actual.overflow_audit_records is parent.overflow_audit_records
            assert actual.blocked_audits is parent.blocked_audits
            candidate_records = tuple(item.candidate for item in actual.candidate_audits)
            assert to_deterministic_json(candidate_records) == to_deterministic_json(parent.candidates)
            assert all(left is right for left, right in zip(candidate_records, parent.candidates, strict=True))
            assert candidate_records[0] is parent.finalization_result.original_candidate
            rows = len(parent.receipt_output.items)
            count = len(candidate_records)
            for item in actual.candidate_audits:
                assert item.target_field is parent.method_ready_field.original_b2_field
                assert item.receipt_total_operand.b2_field is parent.receipt_output.receipt_total
                if receipt == "multi-item":
                    row_index = item.substitution_position.item_row_index
                    assert item.substitution_position.item_row is parent.receipt_output.items[row_index]
                    assert rows == 2
                else:
                    assert item.substitution_position.item_row is None
                for observed_row, source_row in zip(item.item_rows, parent.receipt_output.items, strict=True):
                    assert observed_row.b2_row is source_row
                    assert all(observed.b2_field is original for observed, original in
                               zip(observed_row.operands, source_row.fields, strict=True))
            tokens = parent.source_evidence.tokens
            use = meter.usage()
            assert use["max_upstream_replays"] == 2
            assert use["max_shared_validations"] == 3 * count
            assert use["max_field_observations"] == 4 + 6 * count + 16 * rows + 12 * count * rows
            assert use["max_token_observations"] == len(tokens)
            assert use["max_polygon_points"] == sum(len(token.polygon) for token in tokens)
            assert hc.usage()["max_upstream_replays"] == before[6]["max_upstream_replays"] + 2
            assert fn.usage()["max_upstream_replays"] > before[5]["max_upstream_replays"]
            assert lm.usage()["max_upstream_replays"] > before[4]["max_upstream_replays"]
            assert ids.usage()["max_hash_calls"] > before[1]["max_hash_calls"]
            if kind != "empty":
                assert owner.division_calls > before[0]
                assert pv.usage()["max_groups"] > before[2]["max_groups"]
                assert rank.usage()["max_divisions"] > before[3]["max_divisions"]
            actual.__post_init__()
            after = meter.usage()
            assert after["max_upstream_replays"] == 3
            assert after["max_token_observations"] == 2 * len(tokens)
            assert after["max_field_observations"] - use["max_field_observations"] == (
                2 + 4 * count + 8 * rows + 8 * count * rows
            )


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_upstream_replay_budget_precedes_dispatch(budget):
    with prepared("empty") as (parent, _):
        original = type(parent).__post_init__
        seen = []

        def observe(actual):
            seen.append(actual)
            original(actual)

        with scope(max_upstream_replays=budget) as meter, patch.object(type(parent), "__post_init__", observe):
            if budget < 2:
                with expect(Code.RESOURCE_LIMIT, "max_upstream_replays"):
                    audit(parent)
                with expect(Code.SCOPE_CLOSED):
                    audit(parent)
            else:
                audit(parent)
            assert len(seen) == meter.usage()["max_upstream_replays"] == min(budget, 2)
            assert all(actual is parent for actual in seen)


def test_actual_detached_value_equal_context_is_dispatched():
    with prepared("empty") as (parent, _):
        prior = audit(parent)
        detached = copy(parent)
        object.__setattr__(prior, "hard_constraint_input", detached)
        seen = []
        original = type(detached).__post_init__

        def observe(actual):
            seen.append(actual)
            original(actual)

        with scope() as meter, patch.object(type(detached), "__post_init__", observe):
            prior.__post_init__()
        assert len(seen) == 1 and seen[0] is detached
        assert meter.usage()["max_upstream_replays"] == 1


@pytest.mark.parametrize("defect", ["coordinates", "confidence", "target", "row", "late-audit"])
def test_mutation_and_late_mismatch_still_reject(defect):
    with prepared("two", 2) as (parent, _):
        with scope() as meter:
            result = audit(parent)
            if defect == "coordinates":
                token = parent.source_evidence.tokens[-1]
                object.__setattr__(token.polygon[0], "x", token.polygon[0].x + 0.125)
            elif defect == "confidence":
                token = parent.source_evidence.tokens[-1]
                object.__setattr__(token, "raw_confidence", 0.01)
            elif defect == "target":
                position = result.candidate_audits[-1].substitution_position
                object.__setattr__(position, "target_field", copy(position.target_field))
            elif defect == "row":
                row = result.candidate_audits[-1].item_rows[0]
                object.__setattr__(row, "b2_row", copy(row.b2_row))
            else:
                last = copy(result.candidate_audits[-1])
                object.__setattr__(last, "candidate", copy(last.candidate))
                object.__setattr__(result, "candidate_audits", (*result.candidate_audits[:-1], last))
            with pytest.raises(operands.HardConstraintOperandIntegrityError):
                result.__post_init__()
            assert meter.state == "FAILED"


def test_foreign_thread_task_nesting_and_scope_reuse():
    orphan = scope()
    with expect(Code.CONTEXT_SCOPE_REQUIRED):
        with orphan:
            pytest.fail("OP01 entered without HC01")
    with expect(Code.INVALID_SCOPE):
        with orphan:
            pytest.fail("Failed scope reentered")

    async def exercise():
        with numeric_only() as meter:
            def foreign():
                with expect(Code.FOREIGN_SCOPE):
                    operands._number_fingerprint(1)

            async def other_task():
                foreign()

            await asyncio.create_task(other_task())
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(copy_context().run, foreign).result()
            saved = meter.usage()
            saved["max_fingerprints"] = 99
            assert meter.usage()["max_fingerprints"] == 0
            with expect(Code.INVALID_SCOPE):
                with scope():
                    pytest.fail("Nested OP01 scope entered")
        with expect(Code.INVALID_SCOPE):
            with meter:
                pytest.fail("Closed scope reentered")

    asyncio.run(exercise())

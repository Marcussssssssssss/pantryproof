"""V202 byte, ownership, dispatch and independent reservation oracles."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from copy import copy
from dataclasses import replace
from decimal import Decimal
from functools import wraps
from unittest.mock import patch

import pytest

from pipeline.proposed import hard_constraint_contracts_v2 as v2
from pipeline.proposed import hard_constraint_v2_serialization_meter_v1 as meter
from pipeline.proposed.contracts import CandidateRecordV1
from pipeline.proposed.owned_numeric_producer_v1 import current_owned_numeric_scope_v1
import test_proposed_hard_constraint_v2_replay_meter_v1 as prior


Code = meter.HardConstraintV2SerializationCodeV1
State = v2.RuleOutcomeStateV2


def scope(**limits):
    return meter.HardConstraintV2SerializationScopeV1(
        profile=meter.HardConstraintV2SerializationProfileV1(**(dict(
            max_depth=32, max_integer_bits=64, max_decimal_coefficient_digits=64,
            max_decimal_exponent_magnitude=340, max_input_codepoints=200_000,
            max_input_utf8_bytes=400_000, max_output_codepoints=200_000,
            max_output_utf8_bytes=400_000, max_escape_expansion=20_000,
            max_json_tokens=20_000, max_array_elements=5_000, max_object_members=10_000,
            max_dictionary_slots=12_000_000, max_set_slots=100_000,
            max_key_comparisons=30_000_000, max_records=2_000,
            max_validator_dispatches=2_000, max_decimal_recipes=100,
            max_temporary_slots=5_000_000, max_work_units=1_200_000_000,
        ) | limits)),
    )


@contextmanager
def selected(**limits):
    with prior.selected() as v201, scope(**limits) as v202:
        yield v201, v202


def refused(limit):
    return pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1,
                         check=lambda exc: exc.code is Code.RESOURCE_LIMIT and exc.limit == limit)


def minimal(*, text="PANTRY MART"):
    case = prior._case()
    profile = prior._profile(case, case.theta(), minimal=True)
    return case.result((State.PASS,), c0=case.original(value=text), profile=profile)


@pytest.mark.parametrize("rich", [False, True])
def test_genuine_byte_round_trip_with_all_record_kinds(rich):
    case = prior._case()
    c0 = case.original(value='É 中 😀 " \x00 \t \\ ' * 32)
    if rich:
        candidate = case.altered(c0)
        result = case.result(candidate=candidate, c0=c0)
        first, *rest = result.rule_outcomes
        extra = replace(first.evidence_references[0], reference_id="synthetic-second-evidence")
        first = replace(first, evidence_references=(*first.evidence_references, extra))
        result = replace(result, rule_outcomes=(first, *rest))
    else:
        result = minimal(text=c0.value)
    expected = v2.constraint_result_v2_to_json(result)
    with selected() as (upstream, budget):
        decoded = v2.constraint_result_v2_from_json(expected)
        after_decode = upstream.usage()
        assert after_decode["max_result_validations"] == 1
        assert after_decode["max_outcomes"] >= 2 * len(result.rule_outcomes)
        emitted = v2.constraint_result_v2_to_json(decoded)
        assert upstream.usage()["max_result_validations"] == 2
        usage = budget.usage()
        assert usage["max_input_utf8_bytes"] == len(expected.encode("utf-8"))
        assert usage["max_output_utf8_bytes"] == len(expected.encode("utf-8"))
        if rich:
            rank = decoded.candidate.preliminary_rank.normalized_edit_similarity
            current_owned_numeric_scope_v1().require_owned(rank)
            assert rank.as_tuple() == Decimal("0.8750").as_tuple()
            assert len(decoded.rule_outcomes[0].evidence_references) == 2
            assert decoded.rule_profile_reference.resource_references
    assert emitted == expected
    assert decoded == result
    assert decoded is not result
    assert decoded.c0_candidate is not decoded.rule_outcomes[0].c0_candidate


def test_aliased_and_equal_detached_subrecords_have_identical_bytes_and_charges():
    original = minimal()
    detached = copy(original.candidate)
    assert detached is not original.candidate and detached == original.candidate
    other = replace(original, candidate=detached)
    with selected() as (_, budget):
        first = v2.constraint_result_v2_to_json(original)
        counts = budget.usage()
        second = v2.constraint_result_v2_to_json(other)
        assert budget.usage() == {name: 2 * count for name, count in counts.items()}
    assert first == second


@pytest.mark.parametrize("offset", [-1, 0, 1])
@pytest.mark.parametrize("limit", ["max_output_codepoints", "max_output_utf8_bytes"])
def test_real_encoder_output_bound_precedes_conversion_and_dump(limit, offset):
    result = minimal(text='😀\t"\\é')
    known = v2.constraint_result_v2_to_json(result)
    expected = len(known.encode("utf-8")) if limit.endswith("bytes") else len(known)
    with selected(**{limit: expected + offset}), \
         patch.object(v2, "_json_value", wraps=v2._json_value) as conversion, \
         patch.object(v2.json, "dumps", wraps=v2.json.dumps) as dump:
        if offset < 0:
            with refused(limit):
                v2.constraint_result_v2_to_json(result)
            conversion.assert_not_called()
            dump.assert_not_called()
        else:
            assert v2.constraint_result_v2_to_json(result) == known
            dump.assert_called_once()


def run_helper_phase(direction):
    """Test-only entry to isolate small formulas from full-record dispatch."""
    def decorate(function):
        @wraps(function)
        def invoke(*args):
            scope = meter._ACTIVE.get()
            scope._check()
            scope._phase = direction
            try:
                return function(*args)
            except BaseException:
                scope._state = "FAILED"
                raise
            finally:
                scope._phase = None
        return invoke
    return decorate


@run_helper_phase("decode")
def parse_only(payload):
    return meter.load_json(payload, v2._unique_json_object)


@run_helper_phase("encode")
def one_string(value):
    meter.preflight_encode(value, str)
    return v2._json_value(value)


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_escape_expansion_oracle(offset):
    # Four short escapes (one extra character each), one long escape (five).
    value = '"\\\n\t\x00é😀'
    with selected(max_escape_expansion=9 + offset) as (_, budget), \
         patch.object(v2, "_json_value", wraps=v2._json_value) as conversion:
        if offset < 0:
            with refused("max_escape_expansion"):
                one_string(value)
            conversion.assert_not_called()
        else:
            assert one_string(value) == value
            used = budget.usage()
            assert used["max_escape_expansion"] == 9
            assert used["max_output_codepoints"] == 18
            assert used["max_output_utf8_bytes"] == 22


@pytest.mark.parametrize("offset", [-1, 0, 1])
@pytest.mark.parametrize(("limit", "count"), [
    ("max_input_codepoints", 24), ("max_input_utf8_bytes", 28),
    ("max_depth", 3), ("max_array_elements", 3), ("max_object_members", 2),
    ("max_json_tokens", 8),
])
def test_preparser_admission_and_sentinel(limit, count, offset):
    # 1 object + 2 key strings + 2 arrays + 3 scalar occurrences.
    payload = '{"a":["é😀",[0]],"b":0}  '
    with selected(**{limit: count + offset}), patch.object(json, "loads", wraps=json.loads) as load:
        if offset < 0:
            with refused(limit):
                parse_only(payload)
            load.assert_not_called()
        else:
            assert parse_only(payload) == {"a": ["é😀", [0]], "b": 0}
            load.assert_called_once()


@pytest.mark.parametrize("offset", [-1, 0, 1])
@pytest.mark.parametrize(("limit", "count"), [
    ("max_dictionary_slots", 68), ("max_key_comparisons", 22),
])
def test_one_member_native_key_memo_prepaid(limit, count, offset):
    # Isolate pre-parse memo from the parser's separately charged object hook.
    # Initial capacity 8, 8*8 + 4*1 slots = 68; 8 + 14 comparison opportunities.
    with selected(**{limit: count + offset}) as (_, budget), \
         patch.object(json, "loads", return_value={}) as native:
        if offset < 0:
            with refused(limit):
                parse_only('{"a":0}')
            native.assert_not_called()
        else:
            parse_only('{"a":0}')
            native.assert_called_once()
            assert budget.usage()[limit] == count


@pytest.mark.parametrize("offset", [-1, 0, 1])
@pytest.mark.parametrize("limit", ["max_records", "max_validator_dispatches"])
def test_decoder_dispatch_boundary_before_root_constructor(limit, offset):
    # Minimal payload: root, outcome, four candidates each with provenance and span,
    # four configurations, two profiles, three rule specs, one evidence = 24.
    payload = v2.constraint_result_v2_to_json(minimal())
    with selected(**{limit: 24 + offset}) as (_, budget), \
         patch.object(v2.ConstraintResultV2, "__post_init__",
                      autospec=True, side_effect=v2.ConstraintResultV2.__post_init__) as validate:
        if offset < 0:
            with refused(limit):
                v2.constraint_result_v2_from_json(payload)
            validate.assert_not_called()
        else:
            assert v2.constraint_result_v2_from_json(payload).rule_outcomes
            validate.assert_called_once()
            assert budget.usage()[limit] == 24


@run_helper_phase("decode")
def candidate_only(payload):
    return v2._candidate(meter.load_json(payload, v2._unique_json_object))


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_shared_set_storage_precedes_shared_candidate_validator(offset):
    # One token uniqueness set and one candidate provenance uniqueness set,
    # each with an initial 8-slot table and storage factor 2.
    payload = json.dumps(json.loads(v2.constraint_result_v2_to_json(minimal()))["candidate"])
    with selected(max_set_slots=32 + offset), \
         patch.object(CandidateRecordV1, "__post_init__", autospec=True,
                      side_effect=CandidateRecordV1.__post_init__) as validate:
        if offset < 0:
            with refused("max_set_slots"):
                candidate_only(payload)
            validate.assert_not_called()
        else:
            assert candidate_only(payload) == minimal().candidate


@run_helper_phase("decode")
def decimal_only(text):
    return v2._decimal(text, "synthetic")


@pytest.mark.parametrize("spelling", ["-0.000", "+.1250", "0.000001", "-0E+9", "0E-14",
                                        " _.1250_ ", "\u00a0+٠.١٢_٥٠e-1\u00a0", "000.0010E+1"])
def test_owned_decimal_preserves_legacy_sign_coefficient_and_quantum(spelling):
    expected = v2._decimal(spelling, "synthetic")
    with selected():
        actual = decimal_only(spelling)
        current_owned_numeric_scope_v1().require_owned(actual)
        assert actual.as_tuple() == expected.as_tuple()


@pytest.mark.parametrize("offset", [-1, 0, 1])
@pytest.mark.parametrize("limit", ["max_decimal_coefficient_digits", "max_decimal_exponent_magnitude"])
def test_decimal_width_and_quantum_before_owned_constructor(offset, limit):
    # -.0123 => sign 1, three coefficient digits, quantum -4.
    cap = 3 if limit.endswith("digits") else 4
    with selected(**{limit: cap + offset}):
        owner = current_owned_numeric_scope_v1()
        with patch.object(type(owner), "construct_decimal", autospec=True,
                          side_effect=type(owner).construct_decimal) as construct:
            if offset < 0:
                with refused(limit):
                    decimal_only("-.0123")
                construct.assert_not_called()
            else:
                assert decimal_only("-.0123").as_tuple() == (1, (1, 2, 3), -4)
                construct.assert_called_once()


@pytest.mark.parametrize("payload", ['{"a":0,"a":0}', '{"a":0,"\\u0061":0}',
                                     '{"a":NaN}', '[1.25]', '{"\\ud800":0}', '[[}'])
def test_invalid_parser_inputs_abort_selected_scope(payload):
    with selected() as (_, budget):
        with pytest.raises(v2.HardConstraintSerializationError):
            parse_only(payload)
        assert budget.state == "FAILED"
        with pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1,
                           check=lambda exc: exc.code is Code.INVALID_SCOPE):
            parse_only("{}")


@pytest.mark.parametrize("change", ["missing", "extra", "enum", "late", "decimal"])
def test_real_decoder_rejects_invalid_nested_records(change):
    original = prior._case().result(candidate=prior._case().altered())
    data = json.loads(v2.constraint_result_v2_to_json(original))
    if change == "missing":
        del data["record_version"]
    elif change == "extra":
        data["extra"] = 0
    elif change == "enum":
        data["rule_outcomes"][0]["state"] = "UNKNOWN"
    elif change == "late":
        data["rule_outcomes"][-1]["rule_outcome_id"] = data["rule_outcomes"][0]["rule_outcome_id"]
    else:
        data["candidate"]["preliminary_rank"]["normalized_edit_similarity"] = "0.12e+"
    payload = json.dumps(data)
    with pytest.raises(v2.HardConstraintSerializationError):
        v2.constraint_result_v2_from_json(payload)
    with selected() as (_, budget), pytest.raises(v2.HardConstraintSerializationError):
        try:
            v2.constraint_result_v2_from_json(payload)
        finally:
            assert budget.state == "FAILED"


def test_bounded_integer_and_unowned_decimal_refuse():
    result = prior._case().result(candidate=prior._case().altered())
    with selected(max_integer_bits=8), refused("max_integer_bits"):
        parse_only('[256]')
    with selected() as (_, budget), patch.object(json, "dumps") as dump:
        with prior.expect(prior.Code.INVALID_NUMERIC_OWNERSHIP):
            v2.constraint_result_v2_to_json(result)
        dump.assert_not_called()
        assert budget.state == "FAILED"


@pytest.mark.parametrize("spelling", ["-0e+5", "-0.000E-10", "0.000001", "0.0000001", "+00.5_00"])
def test_public_decimal_roundtrip_for_scientific_boundary_and_signed_zero(spelling):
    case = prior._case()
    result = case.result(candidate=case.altered())
    original = v2.constraint_result_v2_to_json(result)
    changed = original.replace('"0.8750"', json.dumps(spelling))
    canonical = original.replace('"0.8750"', json.dumps(str(Decimal(spelling))))
    with selected() as (_, budget):
        decoded = v2.constraint_result_v2_from_json(changed)
        assert decoded.candidate.preliminary_rank.normalized_edit_similarity.as_tuple() == Decimal(spelling).as_tuple()
        assert v2.constraint_result_v2_to_json(decoded) == canonical
        assert budget.usage()["max_output_utf8_bytes"] == len(canonical.encode("utf-8"))


def test_selected_does_not_coerce_an_input_string_subclass():
    class Untrusted(str):
        def __len__(self):
            pytest.fail("Input length was called before exact type admission")

    payload = Untrusted(v2.constraint_result_v2_to_json(minimal()))
    with selected(), patch.object(json, "loads") as native:
        with pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1,
                           check=lambda exc: exc.code is Code.INVALID_SHAPE):
            v2.constraint_result_v2_from_json(payload)
        native.assert_not_called()


@pytest.mark.parametrize("name,args", [
    ("constraint_result_v2_to_json", (None,)), ("constraint_result_v2_from_json", ("{}",)),
    ("_json_value", (None,)), ("_decimal", ("0", "test")),
    ("_unique_json_object", ([],)), ("_candidate", ({},)),
])
def test_v201_only_exclusion_restored_after_v202_closes(name, args):
    with prior.selected():
        with scope() as budget:
            assert budget.state == "OPEN"
        assert budget.state == "CLOSED"
        with prior.expect(prior.Code.SERIALIZATION_OUT_OF_SCOPE):
            getattr(v2, name)(*args)


def test_unentered_missing_closed_and_direct_helper_refusals():
    with pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1,
                       check=lambda exc: exc.code is Code.V201_SCOPE_REQUIRED), scope():
        pytest.fail("V202 opened without V201")
    with selected() as (_, budget):
        with pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1,
                           check=lambda exc: exc.code is Code.INVALID_SCOPE):
            v2._decimal("0", "test")
        assert budget.state == "FAILED"
        with pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1):
            parse_only("{}")
    with prior.selected(), pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1), budget:
        pytest.fail("Failed V202 reopened")


def test_no_alternate_codec_entry_or_direct_wrapped_call_authorizes_helpers():
    @meter._codec("decode")
    def alternate():
        pytest.fail("An alternate codec entered the authorized phase")

    with selected(), pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1,
                                   check=lambda exc: exc.code is Code.INVALID_SCOPE):
        alternate()
    with selected(), pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1,
                                   check=lambda exc: exc.code is Code.INVALID_SCOPE):
        v2.constraint_result_v2_from_json.__wrapped__("{}")


def test_selected_requires_pinned_native_json_dispatch():
    with prior.selected(), patch.object(json.encoder, "c_make_encoder", None), \
         pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1,
                       check=lambda exc: exc.code is Code.UNSUPPORTED_RUNTIME), scope():
        pytest.fail("V202 accepted a different JSON implementation")


def test_foreign_thread_and_task_access():
    async def exercise():
        with selected() as (_, budget):
            with ThreadPoolExecutor(1) as pool:
                child_context = copy_context()
                foreign = pool.submit(child_context.run, parse_only, "{}")
                with pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1,
                                   check=lambda exc: exc.code is Code.FOREIGN_SCOPE):
                    foreign.result()

            async def child():
                return parse_only("{}")

            with pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1,
                               check=lambda exc: exc.code is Code.FOREIGN_SCOPE):
                await asyncio.create_task(child())
            assert budget.state == "OPEN"
            assert parse_only("{}") == {}

    asyncio.run(exercise())


def test_v201_budget_failure_aborts_v202_without_using_legacy():
    value = minimal()
    with prior.selected(max_candidate_validations=1), scope() as budget, \
         patch.object(json, "dumps") as dump:
        with prior.expect(prior.Code.RESOURCE_LIMIT, "max_candidate_validations"):
            v2.constraint_result_v2_to_json(value)
        assert budget.state == "FAILED"
        dump.assert_not_called()
        with pytest.raises(meter.HardConstraintV2SerializationMeterErrorV1):
            v2.constraint_result_v2_to_json(value)

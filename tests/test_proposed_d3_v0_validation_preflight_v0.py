from decimal import Decimal

import pytest

from pipeline.contracts import OcrSourceToken, Point
from pipeline.proposed.contracts import SourceCharacterSpanV1
from pipeline.proposed.d3_v0_validation_preflight_v0 import (
    PreflightError,
    PreflightErrorCode,
    PreflightLimitsV0,
    PreflightProbeV0,
    preflight_d3_v0_shape,
)
from pipeline.proposed.feature_construction import FeatureConstructionResultV0


def _limits(**changes):
    values = {
        "max_depth": 12,
        "max_occurrences": 100,
        "max_codepoints": 32,
        "max_utf8_bytes": 100,
        "max_int_bits": 16,
        "max_work_units": 200,
    }
    return PreflightLimitsV0(**(values | changes))


def _probe(*, text="a", number=None, children=(), capture="b"):
    return PreflightProbeV0(text=text, number=number, children=children, _capture=capture)


def _raw_record(cls, **fields):
    record = object.__new__(cls)
    for name, value in fields.items():
        object.__setattr__(record, name, value)
    return record


def _reject(value, code, path, *, limit_field=None, **limits):
    with pytest.raises(PreflightError) as exc_info:
        preflight_d3_v0_shape(value, limits=_limits(**limits))
    error = exc_info.value
    assert error.code is code
    assert error.path == path
    assert error.limit_field == limit_field
    return error


def test_valid_probe_accounts_for_nodes_dictionary_keys_and_unicode():
    probe = _probe(text="é", number=-0.0, capture="λ")
    usage = preflight_d3_v0_shape(
        probe,
        limits=_limits(max_depth=1, max_occurrences=5, max_utf8_bytes=4, max_work_units=11),
    )

    assert usage.occurrences == 5
    assert usage.maximum_depth == 1
    assert usage.utf8_bytes == 4
    assert usage.work_units == 11
    assert probe.number.hex() == "-0x0.0p+0"
    assert probe._capture == "λ"


def test_exact_point_span_and_token_shapes_do_not_call_legacy_validators(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("legacy validation must never run during preflight")

    monkeypatch.setattr(OcrSourceToken, "__post_init__", forbidden)
    monkeypatch.setattr(SourceCharacterSpanV1, "__post_init__", forbidden)
    monkeypatch.setattr(FeatureConstructionResultV0, "__post_init__", forbidden)
    point = _raw_record(Point, x=0, y=-0.0)
    polygon = (point, point, point)
    token = _raw_record(
        OcrSourceToken,
        receipt_id="r",
        token_id="t",
        original_text="x",
        polygon=polygon,
        raw_confidence=None,
    )
    span = _raw_record(
        SourceCharacterSpanV1,
        token_id="t",
        start=0,
        end=1,
        text="x",
        record_version="1",
    )
    root = _probe(children=(token, span))
    before = vars(root).copy()

    usage = preflight_d3_v0_shape(root, limits=_limits())

    assert usage.occurrences == 26
    assert usage.maximum_depth == 5
    assert usage.utf8_bytes == 8
    assert usage.work_units == 38
    assert vars(root).keys() == before.keys()
    assert all(vars(root)[key] is value for key, value in before.items())
    assert token.polygon is polygon
    assert all(member is point for member in token.polygon)
    assert point.y.hex() == "-0x0.0p+0"
    assert span.start == 0
    assert span.end == 1
    _reject(
        object.__new__(FeatureConstructionResultV0),
        PreflightErrorCode.UNSUPPORTED_RECORD,
        "root",
    )


def test_record_subclasses_and_unknown_nested_records_are_rejected():
    class DerivedProbe(PreflightProbeV0):
        pass

    _reject(DerivedProbe("a", None, (), "b"), PreflightErrorCode.UNSUPPORTED_RECORD, "root")
    _reject(
        _probe(children=(object(),)),
        PreflightErrorCode.UNSUPPORTED_RECORD,
        "root.children[0]",
    )


def test_container_subclass_is_rejected_without_user_iteration():
    class HostileTuple(tuple):
        def __iter__(self):
            raise AssertionError("caller iterator must not run")

        def __len__(self):
            raise AssertionError("caller length must not run")

    _reject(
        _probe(children=HostileTuple()),
        PreflightErrorCode.INVALID_STRUCTURE,
        "root.children",
    )


def test_dictionary_subclass_is_rejected_before_inspection():
    class HostileDict(dict):
        def __len__(self):
            raise AssertionError("caller length must not run")

        def __iter__(self):
            raise AssertionError("caller iterator must not run")

    probe = _probe()
    object.__setattr__(probe, "__dict__", HostileDict(vars(probe)))
    _reject(probe, PreflightErrorCode.INVALID_STRUCTURE, "root")


def test_bad_limit_value_is_rejected_before_root_admission():
    _reject(
        object(),
        PreflightErrorCode.INVALID_SCALAR,
        "limits.max_work_units",
        max_work_units=True,
    )


def test_missing_legacy_slot_is_rejected_without_initializing_it():
    point = _raw_record(Point, x=0)
    _reject(point, PreflightErrorCode.MISSING_FIELD, "root.y")
    assert not hasattr(point, "y")


def test_missing_private_capture_is_rejected_without_initialization():
    probe = _probe()
    vars(probe).pop("_capture")

    _reject(probe, PreflightErrorCode.MISSING_FIELD, "root._capture")

    assert "_capture" not in vars(probe)


def test_unexpected_private_capture_is_rejected_without_leaking_its_name():
    probe = _probe()
    extra_name = "_private-synthetic-evidence"
    vars(probe)[extra_name] = object()

    error = _reject(probe, PreflightErrorCode.UNEXPECTED_FIELD, "root")

    assert extra_name not in str(error)
    assert extra_name in vars(probe)


def test_dictionary_keys_are_type_checked_before_declared_field_lookup():
    class CollisionKey:
        def __hash__(self):
            return hash("_capture")

        def __eq__(self, other):
            raise AssertionError("collision comparison must not run")

        def __repr__(self):
            raise AssertionError("caller representation must not run")

    probe = _probe()
    vars(probe).pop("_capture")
    vars(probe)[CollisionKey()] = "not a capture"

    _reject(probe, PreflightErrorCode.UNEXPECTED_FIELD, "root")


def test_unsupported_record_check_avoids_metaclass_dispatch():
    class HostileMeta(type):
        def __hash__(cls):
            raise AssertionError("caller class hash must not run")

        def __eq__(cls, other):
            raise AssertionError("caller class equality must not run")

        def __repr__(cls):
            raise AssertionError("caller class representation must not run")

    class Foreign(metaclass=HostileMeta):
        pass

    _reject(Foreign(), PreflightErrorCode.UNSUPPORTED_RECORD, "root")


def test_active_path_cycle_is_rejected_before_descending():
    probe = _probe()
    object.__setattr__(probe, "children", (probe,))

    _reject(probe, PreflightErrorCode.CYCLE, "root.children[0]", max_depth=1)

    assert probe.children[0] is probe


def test_repeated_acyclic_aliases_charge_each_occurrence():
    point = _raw_record(Point, x=0, y=0.5)
    probe = _probe(children=(point, point))

    usage = preflight_d3_v0_shape(probe, limits=_limits(max_occurrences=11))

    assert usage.occurrences == 11
    assert usage.maximum_depth == 3
    _reject(
        probe,
        PreflightErrorCode.RESOURCE_LIMIT_EXCEEDED,
        "root._capture",
        limit_field="max_occurrences",
        max_occurrences=10,
    )


def test_depth_boundary_and_first_tuple_child_are_deterministic():
    _reject(
        _probe(),
        PreflightErrorCode.RESOURCE_LIMIT_EXCEEDED,
        "root.text",
        limit_field="max_depth",
        max_depth=0,
    )
    _reject(
        _probe(children=(_raw_record(Point, x=0, y=1), object())),
        PreflightErrorCode.RESOURCE_LIMIT_EXCEEDED,
        "root.children[0]",
        limit_field="max_occurrences",
        max_occurrences=4,
    )


def test_codepoint_and_cumulative_utf8_limits_are_distinct():
    _reject(
        _probe(text="éé"),
        PreflightErrorCode.RESOURCE_LIMIT_EXCEEDED,
        "root.text",
        limit_field="max_codepoints",
        max_codepoints=1,
    )
    _reject(
        _probe(text="é", capture="λ"),
        PreflightErrorCode.RESOURCE_LIMIT_EXCEEDED,
        "root._capture",
        limit_field="max_utf8_bytes",
        max_utf8_bytes=3,
    )


@pytest.mark.parametrize("text", ["\ud800", "\udfff"], ids=["high-surrogate", "low-surrogate"])
def test_malformed_unicode_is_rejected_without_receipt_text_in_the_error(text):
    probe = _probe(text=text)
    error = _reject(probe, PreflightErrorCode.INVALID_SCALAR, "root.text")

    assert text not in str(error)
    assert error.__context__ is None
    assert probe.text is text


def test_budget_rejects_before_malformed_unicode_would_be_encoded():
    _reject(
        _probe(text="x\ud800"),
        PreflightErrorCode.RESOURCE_LIMIT_EXCEEDED,
        "root.text",
        limit_field="max_utf8_bytes",
        max_utf8_bytes=1,
    )
    _reject(
        _probe(text="\ud800"),
        PreflightErrorCode.RESOURCE_LIMIT_EXCEEDED,
        "root.text",
        limit_field="max_work_units",
        max_work_units=6,
    )


@pytest.mark.parametrize("number", [True, float("inf"), float("-inf"), float("nan")])
def test_boolean_and_nonfinite_native_floats_are_invalid(number):
    _reject(_probe(number=number), PreflightErrorCode.INVALID_SCALAR, "root.number")


def test_exact_integer_bit_limit_precedes_conversion_or_formatting():
    for accepted in (0, 255, -255):
        preflight_d3_v0_shape(_probe(number=accepted), limits=_limits(max_int_bits=8))
    for rejected in (256, -256, 1 << 100_000):
        _reject(
            _probe(number=rejected),
            PreflightErrorCode.RESOURCE_LIMIT_EXCEEDED,
            "root.number",
            limit_field="max_int_bits",
            max_int_bits=8,
        )


@pytest.mark.parametrize(
    "value",
    [Decimal("1.00"), Decimal("1E-999999"), Decimal("NaN")],
    ids=["ordinary", "large-exponent", "non-finite"],
)
def test_already_constructed_decimal_is_explicitly_unsupported(value):
    probe = _probe(number=value)

    _reject(probe, PreflightErrorCode.UNSUPPORTED_SCALAR, "root.number")

    assert probe.number is value


def test_numeric_and_string_subclasses_do_not_dispatch_conversion_or_encoding():
    class HostileInt(int):
        def __int__(self):
            raise AssertionError("caller numeric conversion must not run")

        def __float__(self):
            raise AssertionError("caller numeric conversion must not run")

        def bit_length(self):
            raise AssertionError("caller bit-length dispatch must not run")

        def __repr__(self):
            raise AssertionError("caller representation must not run")

    class HostileString(str):
        def encode(self, *args, **kwargs):
            raise AssertionError("caller encoding must not run")

        def __len__(self):
            raise AssertionError("caller string length must not run")

    _reject(_probe(number=HostileInt(1)), PreflightErrorCode.INVALID_SCALAR, "root.number")
    _reject(_probe(text=HostileString("x")), PreflightErrorCode.INVALID_SCALAR, "root.text")


def test_scalar_type_policy_applies_to_legacy_numeric_leaves():
    point = _raw_record(Point, x=Decimal("0.25"), y=0.5)
    _reject(point, PreflightErrorCode.UNSUPPORTED_SCALAR, "root.x")
    span = _raw_record(
        SourceCharacterSpanV1,
        token_id="t",
        start=1.0,
        end=2,
        text="x",
        record_version="1",
    )
    _reject(span, PreflightErrorCode.INVALID_SCALAR, "root.start")


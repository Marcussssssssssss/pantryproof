"""Synthetic shape and resource preflight for a closed subset of D3/V0 inputs."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto
from math import isfinite

from pipeline.contracts import OcrSourceToken, Point
from pipeline.proposed.contracts import SourceCharacterSpanV1


class PreflightErrorCode(Enum):
    UNSUPPORTED_RECORD = "UNSUPPORTED_RECORD"
    INVALID_STRUCTURE = "INVALID_STRUCTURE"
    MISSING_FIELD = "MISSING_FIELD"
    UNEXPECTED_FIELD = "UNEXPECTED_FIELD"
    INVALID_SCALAR = "INVALID_SCALAR"
    UNSUPPORTED_SCALAR = "UNSUPPORTED_SCALAR"
    CYCLE = "CYCLE"
    RESOURCE_LIMIT_EXCEEDED = "RESOURCE_LIMIT_EXCEEDED"


class PreflightError(ValueError):
    def __init__(
        self, code: PreflightErrorCode, path: str, limit_field: str | None = None
    ) -> None:
        super().__init__(code.value)
        self.code = code
        self.path = path
        self.limit_field = limit_field


@dataclass(frozen=True, slots=True)
class PreflightLimitsV0:
    max_depth: int
    max_occurrences: int
    max_codepoints: int
    max_utf8_bytes: int
    max_int_bits: int
    max_work_units: int


@dataclass(frozen=True, slots=True)
class PreflightUsageV0:
    """Logical counters for the inspection that just ran."""

    occurrences: int
    maximum_depth: int
    utf8_bytes: int
    work_units: int


@dataclass(frozen=True)
class PreflightProbeV0:
    """Synthetic record for testing private storage and recursive shapes."""

    text: str
    number: int | float | None
    children: tuple[object, ...]
    _capture: str


class _Kind(Enum):
    RECORD = auto()
    RECORDS = auto()
    POINT = auto()
    POINTS = auto()
    TEXT = auto()
    INTEGER = auto()
    NUMBER = auto()
    OPTIONAL_NUMBER = auto()


_POINT_FIELDS = (("x", _Kind.NUMBER), ("y", _Kind.NUMBER))
_TOKEN_FIELDS = (
    ("receipt_id", _Kind.TEXT),
    ("token_id", _Kind.TEXT),
    ("original_text", _Kind.TEXT),
    ("polygon", _Kind.POINTS),
    ("raw_confidence", _Kind.OPTIONAL_NUMBER),
)
_SPAN_FIELDS = (
    ("token_id", _Kind.TEXT),
    ("start", _Kind.INTEGER),
    ("end", _Kind.INTEGER),
    ("text", _Kind.TEXT),
    ("record_version", _Kind.TEXT),
)
_PROBE_FIELDS = (
    ("text", _Kind.TEXT),
    ("number", _Kind.OPTIONAL_NUMBER),
    ("children", _Kind.RECORDS),
    ("_capture", _Kind.TEXT),
)
_PROBE_NAMES = tuple(name for name, _ in _PROBE_FIELDS)
_PROBE_STORAGE = vars(PreflightProbeV0)["__dict__"]
_SLOTTED_RECORDS = tuple(
    (cls, tuple((name, kind, vars(cls)[name]) for name, kind in fields))
    for cls, fields in (
        (Point, _POINT_FIELDS),
        (OcrSourceToken, _TOKEN_FIELDS),
        (SourceCharacterSpanV1, _SPAN_FIELDS),
    )
)
_LIMIT_NAMES = (
    "max_depth",
    "max_occurrences",
    "max_codepoints",
    "max_utf8_bytes",
    "max_int_bits",
    "max_work_units",
)
_LIMIT_SLOTS = tuple((name, vars(PreflightLimitsV0)[name]) for name in _LIMIT_NAMES)
_LIMIT_MAX = (1 << 31) - 1
_TEXT_CHUNK = 256


@dataclass(frozen=True, slots=True)
class _Path:
    parent: _Path | None
    segment: str

    def error(
        self, code: PreflightErrorCode, limit_field: str | None = None
    ) -> PreflightError:
        segments: list[str] = []
        current: _Path | None = self
        while current is not None:
            segments.append(current.segment)
            current = current.parent
        return PreflightError(code, "".join(reversed(segments)), limit_field)


_Visit = tuple[object, _Kind, _Path]


def _check_limits(limits: PreflightLimitsV0) -> None:
    if type(limits) is not PreflightLimitsV0:
        raise PreflightError(PreflightErrorCode.INVALID_STRUCTURE, "limits")
    for name, slot in _LIMIT_SLOTS:
        path = f"limits.{name}"
        try:
            limit = slot.__get__(limits, PreflightLimitsV0)
        except AttributeError:
            raise PreflightError(PreflightErrorCode.MISSING_FIELD, path) from None
        minimum = 0 if name == "max_depth" else 1
        if type(limit) is not int or not minimum <= limit <= _LIMIT_MAX:
            raise PreflightError(PreflightErrorCode.INVALID_SCALAR, path)


class _Budget:
    def __init__(self, limits: PreflightLimitsV0) -> None:
        self.limits = limits
        self.occurrences = 0
        self.maximum_depth = 0
        self.utf8_bytes = 0
        self.work_units = 0

    @staticmethod
    def require(value: int, maximum: int, path: _Path, field: str) -> None:
        if value > maximum:
            raise path.error(PreflightErrorCode.RESOURCE_LIMIT_EXCEEDED, field)

    def reserve(self, units: int, path: _Path) -> None:
        total = self.work_units + units
        self.require(total, self.limits.max_work_units, path, "max_work_units")
        self.work_units = total

    def visit(self, depth: int, path: _Path) -> None:
        self.require(depth, self.limits.max_depth, path, "max_depth")
        self.require(
            self.occurrences + 1, self.limits.max_occurrences, path, "max_occurrences"
        )
        self.reserve(1, path)
        self.occurrences += 1
        self.maximum_depth = max(depth, self.maximum_depth)

    def text(self, value: str, path: _Path) -> None:
        size = len(value)
        self.require(size, self.limits.max_codepoints, path, "max_codepoints")
        self.require(
            self.utf8_bytes + size, self.limits.max_utf8_bytes, path, "max_utf8_bytes"
        )
        for start in range(0, size, _TEXT_CHUNK):
            end = min(start + _TEXT_CHUNK, size)
            self.reserve(end - start, path)
            try:
                length = len(value[start:end].encode("utf-8", "strict"))
            except UnicodeEncodeError:
                length = None
            if length is None:
                raise path.error(PreflightErrorCode.INVALID_SCALAR)
            total = self.utf8_bytes + length
            self.require(total, self.limits.max_utf8_bytes, path, "max_utf8_bytes")
            self.utf8_bytes = total


def _probe_children(record: PreflightProbeV0, path: _Path, budget: _Budget) -> Iterator[_Visit]:
    storage = _PROBE_STORAGE.__get__(record, PreflightProbeV0)
    if type(storage) is not dict:
        raise path.error(PreflightErrorCode.INVALID_STRUCTURE)
    if len(storage) > len(_PROBE_NAMES):
        raise path.error(PreflightErrorCode.UNEXPECTED_FIELD)
    # Check every key before any lookup can compare against a foreign key.
    for key in storage:
        budget.reserve(1, path)
        if type(key) is not str or key not in _PROBE_NAMES:
            raise path.error(PreflightErrorCode.UNEXPECTED_FIELD)
    for name, kind in _PROBE_FIELDS:
        child_path = _Path(path, f".{name}")
        try:
            child = storage[name]
        except KeyError:
            raise child_path.error(PreflightErrorCode.MISSING_FIELD) from None
        yield child, kind, child_path


def _slot_children(record: object, fields: tuple, path: _Path) -> Iterator[_Visit]:
    for name, kind, slot in fields:
        child_path = _Path(path, f".{name}")
        try:
            child = slot.__get__(record, type(record))
        except AttributeError:
            raise child_path.error(PreflightErrorCode.MISSING_FIELD) from None
        yield child, kind, child_path


def _tuple_children(value: tuple, item_kind: _Kind, path: _Path) -> Iterator[_Visit]:
    for index, child in enumerate(value):
        yield child, item_kind, _Path(path, f"[{index}]")


def _record_children(value: object, path: _Path, budget: _Budget) -> Iterator[_Visit]:
    cls = type(value)
    if cls is PreflightProbeV0:
        return _probe_children(value, path, budget)
    for supported, fields in _SLOTTED_RECORDS:
        if cls is supported:
            return _slot_children(value, fields, path)
    raise path.error(PreflightErrorCode.UNSUPPORTED_RECORD)


def _check_scalar(value: object, kind: _Kind, path: _Path, budget: _Budget) -> None:
    cls = type(value)
    if kind is _Kind.TEXT:
        if cls is not str:
            raise path.error(PreflightErrorCode.INVALID_SCALAR)
        budget.text(value, path)
        return
    if kind is _Kind.OPTIONAL_NUMBER and value is None:
        return
    if cls is Decimal:
        raise path.error(PreflightErrorCode.UNSUPPORTED_SCALAR)
    if cls is int:
        budget.require(
            int.bit_length(value), budget.limits.max_int_bits, path, "max_int_bits"
        )
        return
    if kind is not _Kind.INTEGER and cls is float and isfinite(value):
        return
    raise path.error(PreflightErrorCode.INVALID_SCALAR)


def preflight_d3_v0_shape(value: object, *, limits: PreflightLimitsV0) -> PreflightUsageV0:
    """Inspect declared storage on a quiescent graph without legacy validation."""
    _check_limits(limits)
    budget = _Budget(limits)
    active: set[int] = set()
    stack: list[tuple[int | None, Iterator[_Visit]]] = [
        (None, iter(((value, _Kind.RECORD, _Path(None, "root")),)))
    ]
    while stack:
        parent_id, pending = stack[-1]
        visit = next(pending, None)
        if visit is None:
            stack.pop()
            if parent_id is not None:
                active.remove(parent_id)
            continue

        item, kind, path = visit
        children = None
        if kind is _Kind.RECORD or kind is _Kind.POINT:
            if kind is _Kind.POINT and type(item) is not Point:
                raise path.error(PreflightErrorCode.INVALID_STRUCTURE)
            children = _record_children(item, path, budget)
        elif kind is _Kind.RECORDS or kind is _Kind.POINTS:
            if type(item) is not tuple:
                raise path.error(PreflightErrorCode.INVALID_STRUCTURE)
            member_kind = _Kind.RECORD if kind is _Kind.RECORDS else _Kind.POINT
            children = _tuple_children(item, member_kind, path)

        if children is not None and id(item) in active:
            raise path.error(PreflightErrorCode.CYCLE)
        budget.visit(len(stack) - 1, path)
        if children is None:
            _check_scalar(item, kind, path, budget)
        else:
            active.add(id(item))
            stack.append((id(item), children))

    return PreflightUsageV0(
        budget.occurrences, budget.maximum_depth, budget.utf8_bytes, budget.work_units
    )

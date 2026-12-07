"""Recognize ancillary metadata following a baseline's anchored date span."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date


_SHORT_YEAR_DATE = re.compile(r"\s*\d{1,2}([/-])\d{1,2}\1\d{2}\s*")
_BOUNDARY = re.compile(r"[\s,;|]+")
_TIME = r"(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\s*[AP]M)?"
_METADATA = rf"(?:{_TIME}|TIME\s*[:=#-]?\s*{_TIME}|(?:SHIFT|POS|TERMINAL|REGISTER|CASHIER)\b\s*[:=#-]?\s*[A-Z0-9]+(?:-[A-Z0-9]+)*)"
_SUFFIX = re.compile(rf"{_METADATA}(?:[\s,;|]+{_METADATA})*", re.IGNORECASE)
BC06_POLICY_VERSION = "bc06-receipt-date-v1"
BC06_RECEIPT_YEAR_INTERVAL = (2000, 2099)
BC06_HEADER_LIMIT = 0.50
_DATE_LABEL = r"(?:(?:PURCHASE|TRANSACTION)\s+)?DATE\b\s*[:#=-]?\s*"
_DATE_OWNER = re.compile(rf"^\s*{_DATE_LABEL}", re.IGNORECASE)
_METADATA_DATE_OWNER = re.compile(
    rf"^\s*(?:SALESPERSON|CASHIER|TERMINAL|SHIFT|POS|REGISTER)\b\s*[:#=-]?\s*"
    rf"[A-Z0-9][A-Z0-9.' -]{{0,60}}?\s+{_DATE_LABEL}", re.IGNORECASE,
)
_RECEIPT_OWNER = re.compile(
    r"^\s*(?:INVOICE|RECEIPT)\s*(?:NO\.?\s*|[#:])\s*[:#]?\s*"
    r"(?=[A-Z0-9./·-]*\d)[A-Z0-9][A-Z0-9./·-]{3,}\s+", re.IGNORECASE,
)
_NON_PURCHASE_DATE = re.compile(
    r"\b(?:EXPIR\w*|EXP|BEST\s+BEFORE|MANUFACTUR\w*|MFG|MEMBERSHIP|VOUCHER|VALID\s+UNTIL)\b",
    re.IGNORECASE,
)
_NUMERIC_DATE_PREFIX = re.compile(
    r"(?P<first>\d{1,2})(?P<separator>[/-])(?P<second>\d{1,2})(?P=separator)(?P<year>\d{4}|\d{2})",
)
_CLOCK_TAIL = re.compile(rf"{_TIME}(?:[\s,;|]+{_METADATA})*", re.IGNORECASE)
_CLOCK_HEADER = re.compile(
    rf"\s*(?:TIME\b\s*[:#=-]?\s*|CASHIER\b\s*[:#=-]?\s*[A-Z0-9][A-Z0-9.' -]*?\s+){_TIME}\s*",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class OwnedNumericDate:
    span: tuple[int, int]
    interpretations: frozenset[date]


def looks_like_short_year_date(text: str) -> bool:
    return _SHORT_YEAR_DATE.fullmatch(text) is not None


def anchored_date_span(
    anchor: re.Match[str], is_complete_date: Callable[[str], object],
) -> tuple[int, int]:
    """Find a complete date followed only by recognized metadata in the anchor body."""
    raw = anchor["body"]
    body = raw.strip()
    start = anchor.start("body") + len(raw) - len(raw.lstrip())
    if not is_complete_date(body):
        for separator in _BOUNDARY.finditer(body):
            prefix = body[:separator.start()]
            if is_complete_date(prefix) and _SUFFIX.fullmatch(body[separator.end():]):
                return start, start + len(prefix)
    return start, start + len(body)


def is_named_clock_header(text: str) -> bool:
    return _CLOCK_HEADER.fullmatch(text) is not None


def owned_bc06_date(text: str, *, adjacent_clock: bool = False) -> OwnedNumericDate | None:
    """Recognize only the extra date shapes and owners authorized for BC06."""
    if _NON_PURCHASE_DATE.search(text):
        return None
    date_label = _DATE_OWNER.match(text)
    metadata_label = _METADATA_DATE_OWNER.match(text)
    receipt_label = _RECEIPT_OWNER.match(text)
    owner = date_label or metadata_label or receipt_label
    if owner is None:
        return None
    value = _NUMERIC_DATE_PREFIX.match(text, owner.end())
    if value is None:
        return None
    suffix = text[value.end():]
    tail = suffix.strip(" ,;|")
    fused = bool(suffix and suffix[0].isdigit())
    short = len(value["year"]) == 2
    if date_label and not short and not fused:
        return None  # BC01 already owns ordinary four-digit dates with this label.
    if receipt_label and not ((tail and _CLOCK_TAIL.fullmatch(tail)) or (not tail and adjacent_clock)):
        return None
    plausible_tail = not tail or bool(_SUFFIX.fullmatch(tail))
    if fused:
        # The fixed four-digit date must be followed directly by a two-digit hour.
        plausible_tail = not short and len(tail) >= 5 and tail[2] == ":" and bool(_CLOCK_TAIL.fullmatch(tail))
    if not plausible_tail:
        return OwnedNumericDate(value.span(), frozenset())

    year = int(value["year"])
    if short:
        first_year, last_year = BC06_RECEIPT_YEAR_INTERVAL
        years = tuple(y for y in range(first_year, last_year + 1) if y % 100 == year)
        if len(years) != 1:
            return OwnedNumericDate(value.span(), frozenset())
        year = years[0]
    a, b = int(value["first"]), int(value["second"])
    possibilities = set()
    for day, month in ((a, b), (b, a)):
        try:
            possibilities.add(date(year, month, day))
        except ValueError:
            continue
    return OwnedNumericDate(value.span(), frozenset(possibilities))

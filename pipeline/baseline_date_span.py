"""Recognize ancillary metadata following a baseline's anchored date span."""

import re
from collections.abc import Callable


_SHORT_YEAR_DATE = re.compile(r"\s*\d{1,2}([/-])\d{1,2}\1\d{2}\s*")
_BOUNDARY = re.compile(r"[\s,;|]+")
_TIME = r"(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\s*[AP]M)?"
_METADATA = rf"(?:{_TIME}|TIME\s*[:=#-]?\s*{_TIME}|(?:SHIFT|POS|TERMINAL|REGISTER|CASHIER)\b\s*[:=#-]?\s*[A-Z0-9]+(?:-[A-Z0-9]+)*)"
_SUFFIX = re.compile(rf"{_METADATA}(?:[\s,;|]+{_METADATA})*", re.IGNORECASE)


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

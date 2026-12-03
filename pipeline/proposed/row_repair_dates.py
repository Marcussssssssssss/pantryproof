"""Source-backed purchase dates for the evaluated row-repair pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
import re
from statistics import mean

from pipeline.baseline_b1 import _Line, _MONTHS, _reading_order_lines
from pipeline.contracts import ReceiptSourceEvidence, SourceEvidenceDecision


_NUMERIC = re.compile(
    r"(?<![\w./-])(?:"
    r"(?P<iso_year>\d{4})\s*(?P<iso_sep>[/-])\s*(?P<iso_month>\d{1,2})"
    r"\s*(?P=iso_sep)\s*(?P<iso_day>\d{1,2})"
    r"|(?P<day>\d{1,2})\s*(?P<sep>[./-])\s*(?P<month>\d{1,2})"
    r"\s*(?P=sep)\s*(?P<year>\d{4}|\d{2})"
    r"|(?P<named_day>\d{1,2})[ -]+(?P<named_month>[A-Z]{3,9})[ -]+(?P<named_year>\d{4})"
    r")(?![\w./-])",
    re.IGNORECASE,
)
_COMPACT = re.compile(r"^(?P<date>(?:19|20)\d{6})(?=\s|$)(?P<tail>.*)$")
_POSITIVE = re.compile(
    r"\b(?:(?:PURCHASE|TRANSACTION|SALE|INVOICE|RECEIPT)\s+)?(?:DATE|TARIKH)\s*(?:[:=#-]\s*)?$",
    re.IGNORECASE,
)
_NEGATIVE = re.compile(
    r"\b(?:"
    r"EXPIRES?|EXPIRED|EXPIRY|EXPIRATION|VALID\s+(?:UNTIL|THRU|THROUGH)|"
    r"TOTALS?\s+UP\s*TO|LOYALTY|(?:POINTS?|MEMBER(?:SHIP)?)\b|"
    r"(?:DUE|BIRTH|PRINT(?:ED)?|REPRINT|DELIVERY|EXPIRY|EXPIRATION|BEST\s+BEFORE)\s+DATE|"
    r"DATE\s+OF\s+BIRTH|BEST\s+BEFORE|USE\s+BY"
    r")\b",
    re.IGNORECASE,
)
_INVOICE_ID = re.compile(
    r"\bINV[OA][IL]CE\s*(?:NO|NUMBER)\.?\s*[:=#-]?\s*[A-Z0-9-]{4,35}\s*$",
    re.IGNORECASE,
)
_RECEIPT_ID = re.compile(
    r"\b(?:REC(?:EIPT)?\s*(?:NO|NUMBER)?|INV\s*NO)\s*[:=#-]?\s*[A-Z0-9-]{4,30}\s*$",
    re.IGNORECASE,
)
_REGISTER_HINT = re.compile(r"\b(?:ST|RG|CH|TR|REGISTER|POS)\s*[:#]\s*\d|\bINV\.?\s*NO\b", re.IGNORECASE)
_CLOCK = r"(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\s*[AP]\s*M)?"
_CLOCK_ONLY = re.compile(_CLOCK, re.IGNORECASE)
_HEADER_CLOCK = re.compile(rf"{_CLOCK}\s+\d{{3,12}}", re.IGNORECASE)
_FOOTER_CLOCK = re.compile(rf"{_CLOCK}(?:\s+\d{{2,12}}){{3,}}", re.IGNORECASE)
_DENSE_TERMINAL = re.compile(r"^\s*(?P<clock>\d{6})[\s|]+\d{3,12}(?:[\s|]+\d{2,12}){1,4}\s*$")
_HEADER_LABELS = re.compile(r"\b(?:TIME|INV\.?\s*NO|INVOICE\s*NO|MNO|MACHINE)\b", re.IGNORECASE)
_TRANSLATION = str.maketrans({"／": "/", "－": "-", "–": "-", "−": "-", "：": ":"})


@dataclass(frozen=True, slots=True)
class PurchaseDateCandidate:
    """One normalized date, with the literal and exact OCR evidence retained."""

    value: str
    observed_text: str
    source_token_ids: tuple[str, ...]
    context_token_ids: tuple[str, ...]
    context: str
    relative_y: float
    confidence: float | None
    short_year: bool
    priority: int

    @property
    def features(self) -> dict[str, float]:
        return {
            "date_context_strength": self.priority / 100,
            "date_confidence": self.confidence if self.confidence is not None else 0.0,
            "date_confidence_available": float(self.confidence is not None),
            "date_top_position": 1.0 - self.relative_y,
            "date_explicit_label": float(self.context in {"date_label", "adjacent_date_label"}),
            "date_transaction_metadata": float(self.context in {"invoice_header", "transaction_timestamp"}),
            "date_retailer_layout": float(self.context in {"compact_terminal_header", "register_footer"}),
            "date_short_year": float(self.short_year),
        }


def _calendar_value(match: re.Match[str]) -> tuple[str, bool] | None:
    short_year = False
    if match["iso_year"] is not None:
        year, month, day = (int(match[g]) for g in ("iso_year", "iso_month", "iso_day"))
    elif match["named_year"] is not None:
        month = _MONTHS.get(match["named_month"].upper())
        if month is None:
            return None
        year, day = int(match["named_year"]), int(match["named_day"])
    else:
        day, month, year = (int(match[g]) for g in ("day", "month", "year"))
        short_year = len(match["year"]) == 2
        if short_year:
            year += 2000
    try:
        return date(year, month, day).isoformat(), short_year
    except ValueError:
        return None


def _context(
    prefix: str, suffix: str, line: _Line, previous: _Line | None, aeon: bool,
) -> tuple[str, int] | None:
    if _NEGATIVE.search(line.text):
        return None
    if _POSITIVE.search(prefix):
        return ("date_label", 100)
    if line.normalized_center_y <= 0.55 and not suffix and _INVOICE_ID.search(prefix):
        return ("invoice_header", 92)
    if not suffix and _HEADER_CLOCK.fullmatch(prefix) and line.normalized_center_y <= 0.55:
        return ("transaction_timestamp", 90)
    if not prefix and _FOOTER_CLOCK.fullmatch(suffix):
        return ("transaction_timestamp", 87)
    if _RECEIPT_ID.search(prefix) and (not suffix or _CLOCK_ONLY.fullmatch(suffix)):
        return ("transaction_timestamp", 86)
    if previous is not None and _is_near(line, previous) and _REGISTER_HINT.search(previous.text):
        if aeon and _CLOCK_ONLY.fullmatch(prefix) and not suffix:
            return ("register_footer", 87)
    if line.normalized_center_y <= 0.55 and previous is not None and not prefix and _is_near(line, previous):
        if _POSITIVE.fullmatch(previous.text.strip()) and (not suffix or _CLOCK_ONLY.fullmatch(suffix)):
            return ("adjacent_date_label", 93)
    if line.normalized_center_y <= 0.52 and (
        (not prefix and (not suffix or _CLOCK_ONLY.fullmatch(suffix)))
        or (not suffix and _CLOCK_ONLY.fullmatch(prefix))
    ):
        return ("plain_header_date", 65)
    return None


def _is_near(line: _Line, previous: _Line) -> bool:
    span = max(line.bottom - line.top, previous.bottom - previous.top)
    return 0 < line.center_y - previous.center_y <= 2.5 * span


def _candidate(
    line: _Line, start: int, end: int, value: str, short_year: bool, context: str, priority: int,
    previous: _Line | None = None,
) -> PurchaseDateCandidate:
    refs = line.refs_for_span(start, end)
    confidences = [
        region.token.raw_confidence for region in line.regions
        if region.token.token_id in refs and region.token.raw_confidence is not None
    ]
    context_ids = line.token_ids + (previous.token_ids if previous is not None else ())
    return PurchaseDateCandidate(
        value, line.text[start:end], refs, tuple(dict.fromkeys(context_ids)), context,
        line.normalized_center_y, mean(confidences) if confidences else None, short_year, priority,
    )


def _compact_candidate(line: _Line, previous: _Line | None, checkers: bool) -> PurchaseDateCandidate | None:
    if line.normalized_center_y > 0.38:
        return None
    match = _COMPACT.fullmatch(line.text)
    if match is None:
        return None
    time_match = _DENSE_TERMINAL.fullmatch(match["tail"])
    has_header = previous is not None and _is_near(line, previous) and _HEADER_LABELS.search(previous.text)
    if time_match is None or not (checkers or has_header):
        return None
    literal = match["date"]
    clock = time_match["clock"]
    try:
        value = date(int(literal[:4]), int(literal[4:6]), int(literal[6:])).isoformat()
        time(int(clock[:2]), int(clock[2:4]), int(clock[4:]))
    except ValueError:
        return None
    return _candidate(line, *match.span("date"), value, False, "compact_terminal_header", 90, previous)


def purchase_date_candidates(
    source: ReceiptSourceEvidence, *, retailer_profile: str | None = None,
) -> tuple[PurchaseDateCandidate, ...]:
    """Find transaction date evidence, rejecting loyalty, expiry and free-form IDs."""
    if source.gate_result.decision is not SourceEvidenceDecision.SUFFICIENT:
        return ()
    lines = _reading_order_lines(source.tokens)
    header = " ".join(line.text for line in lines[:6]).casefold()
    profile = (retailer_profile or "").casefold()
    aeon = bool(re.search(r"\baeon\s+bi[g6]\b", header + " " + profile))
    checkers = bool(re.search(r"\bcheckers\b", header + " " + profile))
    candidates = []
    for index, line in enumerate(lines):
        previous = lines[index - 1] if index else None
        if line.ambiguous_cluster or line.overlapping_order:
            continue
        compact = _compact_candidate(line, previous, checkers)
        if compact is not None:
            candidates.append(compact)
        text = line.text.translate(_TRANSLATION)
        for match in _NUMERIC.finditer(text):
            prefix, suffix = text[:match.start()].strip(), text[match.end():].strip()
            region = _context(prefix, suffix, line, previous, aeon)
            calendar = _calendar_value(match)
            if region is None or calendar is None:
                continue
            context, priority = region
            value, short_year = calendar
            contextual_line = previous if context in {"register_footer", "adjacent_date_label"} else None
            candidates.append(_candidate(line, *match.span(), value, short_year, context, priority, contextual_line))
    return tuple(candidates)


def select_purchase_date(candidates: tuple[PurchaseDateCandidate, ...]) -> PurchaseDateCandidate | None:
    """Select the strongest date only when equally credible readings agree."""
    if not candidates:
        return None
    priority = max(c.priority for c in candidates)
    top = [c for c in candidates if c.priority == priority]
    if len({c.value for c in top}) != 1:
        return None
    return max(top, key=lambda candidate: candidate.confidence if candidate.confidence is not None else -1.0)

"""OCR geometry and text helpers used by the evaluated row-repair pipeline."""

from dataclasses import dataclass
import re
import unicodedata

from pipeline.baseline_b1 import _AMOUNT, _Line, _is_control_line, _item_syntax, _unsafe_nonmonetary_overlap


_MAX_VERTICAL_GAP_HEIGHTS = 1.4


_MAX_LEFT_OFFSET_HEIGHTS = 1.75


_DETAIL = re.compile(
    r"(?P<quantity>[0-9]{1,3}(?:\.[0-9]{1,3})?)\s*"
    r"(?:[x×@]\s*|(?:BAG|BOX|BTL|EA|KG|PACK|PCS?|PKT|SET|TIN|UNITS?)\.?"
    r"(?:\s+1(?=\s|\*)\s*\*?)?\s*@?\s*)"
    r"(?:(?P<barcode>[0-9]{12,14})\s+)?"
    rf"(?P<first>{_AMOUNT})(?:\s+(?P<second>{_AMOUNT}))?",
    re.IGNORECASE,
)


_HEADER_OR_SUMMARY = re.compile(
    r"^(?:(?:INVOICE|INUNO|RECEIPT|REG(?:ISTRATION)?|TEL|PHONE|CASHIER|TERMINAL|"
    r"MEMBER|REPRINT|PAYMENT|NET\s+TOTAL|SUB[ .-]*TOTAL|SAVINGS?|"
    r"VAT|GST|SST|SALES\s+TAX|ROUNDED\s+TOTAL)\b|ITEMS?\s*[#:]|"
    r"(?:DESCRIPTION|ITEM DESCRIPTION|PRODUCT NAME)$)",
    re.IGNORECASE,
)


def _is_description(line: _Line) -> bool:
    return (
        sum(character.isalpha() for character in line.text) >= 3
        and ":" not in line.text
        and not _HEADER_OR_SUMMARY.match(line.text)
        and not _is_control_line(line.text)
        and _item_syntax(line.text) is None
        and _DETAIL.fullmatch(line.text) is None
    )


def _same_item_block(first: _Line, second: _Line) -> bool:
    if any(line.ambiguous_cluster or _unsafe_nonmonetary_overlap(line) for line in (first, second)):
        return False
    height = max(first.bottom - first.top, second.bottom - second.top)
    left_offset = abs(first.regions[0].left - second.regions[0].left)
    return (
        0 < second.center_y - first.center_y <= _MAX_VERTICAL_GAP_HEIGHTS * height
        and left_offset <= _MAX_LEFT_OFFSET_HEIGHTS * height
        and first.regions[-1].right > second.regions[0].left
        and second.regions[-1].right > first.regions[0].left
    )


def _is_bilingual_continuation(previous: _Line, name: _Line) -> bool:
    # Adjacent Latin and Han names can denote one item. Leave this ambiguous
    # layout alone until the experiment declares how to combine both names.
    has_han = any("\u3400" <= character <= "\u9fff" for character in name.text)
    return (
        has_han
        and any(character.isascii() and character.isalpha() for character in previous.text)
        and _is_description(previous)
        and _same_item_block(previous, name)
    )


_FINANCIAL_SUMMARY = re.compile(
    r"(?:sub[-\s]*total|(?:grand|net|final|rounded)\s+total|"
    r"sales\s+tax(?:\s+charged)?|gst|sst|rounding(?:\s+adjustment)?|"
    r"(?:(?:item|member|promo(?:tional)?)\s+)?discount|rebate|voucher|"
    r"cash\s+(?:payment|tendered|change)|payment\s+total|amount\s+paid|balance\s+due)"
    r"(?:\s*(?:\(\s*(?:RM|MYR)\s*\)|(?:RM|MYR|RN)))?\s*[:=]?\s*"
    rf"(?:[+\-−]?\s*{_AMOUNT})?",
    re.IGNORECASE,
)


_ITEM_COUNT_TOTAL = re.compile(
    r"(?:no\.?\s+of\s+items?|qty)\s*:\s*[0-9]+(?:\.[0-9]+)?"
    r"\s+total\s*(?:RM|MYR)?[\s:]*",
    re.IGNORECASE,
)


_PAYABLE = r"(?:AMOUNT\s+(?:DUE|PAYABLE)|TOTAL\s+(?:DUE|PAYABLE)|GRAND\s+TOTAL|NET\s+TOTAL)"


_FINAL = r"(?:(?:FINAL|ROUNDED)\s+TOTAL)"


_TOTAL_LABEL = rf"(?:{_FINAL}|{_PAYABLE}|TOTAL)\b(?:\s*\(\s*RM\s*\))?"


_AFTER_LABEL = r"\s*[:=]*\s*(?:(?:RM|MYR)\s*[:=]+\s*|RN\s+)?"


_TOTAL_LINE = re.compile(rf"(?P<label>{_TOTAL_LABEL}){_AFTER_LABEL}(?P<amount>{_AMOUNT})", re.IGNORECASE)


_TOTAL_LABEL_ONLY = re.compile(rf"{_TOTAL_LABEL}\s*[:=]?", re.IGNORECASE)


_SUMMARY_TOTAL = re.compile(
    rf"(?:TOTA[L!I]\s+SAVINGS?\s*[:=]?\s*(?:{_AMOUNT}|[0-9]+\s+[0-9]{{2}})|"
    rf"(?:QTY\.?|NO\.?\s+OF\s+ITEMS)\s*[:=]?\s*[0-9]+(?:\.[0-9]+)?)\s+"
    rf"(?P<label>TOTA[L!I]){_AFTER_LABEL}(?P<amount>{_AMOUNT})",
    re.IGNORECASE,
)


_AMOUNT_ONLY = re.compile(_AMOUNT, re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class _Candidate:
    priority: int
    value: str
    references: tuple[str, ...]


def _safe(line: _Line) -> bool:
    return not line.ambiguous_cluster and not line.overlapping_order


def _total_candidates(lines: tuple[_Line, ...]) -> list[_Candidate]:
    candidates = []
    for index, line in enumerate(lines):
        if line.normalized_center_y < 0.32 or not _safe(line):
            continue
        match = _TOTAL_LINE.fullmatch(line.text) or _SUMMARY_TOTAL.fullmatch(line.text)
        if match is not None:
            label = match["label"]
            if re.match(_FINAL, label, re.IGNORECASE):
                priority = 4
            elif re.match(_PAYABLE, label, re.IGNORECASE):
                priority = 3
            else:
                priority = 2
            candidates.append(_Candidate(priority, match["amount"], line.refs_for_span(*match.span("amount"))))
        elif _TOTAL_LABEL_ONLY.fullmatch(line.text) and index + 1 < len(lines):
            amount = lines[index + 1]
            if _is_separate_amount(line, amount):
                references = tuple(sorted(set(line.token_ids + amount.token_ids)))
                candidates.append(_Candidate(1, amount.text, references))
    return candidates


def _is_separate_amount(label: _Line, amount: _Line) -> bool:
    height = max(label.bottom - label.top, amount.bottom - amount.top)
    horizontal_gap = amount.regions[0].left - label.regions[-1].right
    return (
        _safe(amount)
        and _AMOUNT_ONLY.fullmatch(amount.text) is not None
        and 0 < amount.center_y - label.center_y <= 1.4 * height
        and amount.regions[-1].right > label.regions[0].left
        and horizontal_gap <= 3 * height
    )


_WHITE_SPACE = re.compile(r"[\u0009-\u000d\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+")


def normalize_description(value: str) -> str:
    if not isinstance(value, str) or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ValueError("Description must be Unicode text without surrogate code points.")
    normalized = _WHITE_SPACE.sub(" ", unicodedata.normalize("NFKC", value).casefold()).strip(" ")
    if not normalized:
        raise ValueError("Available description normalizes to empty text.")
    return normalized


def _edit_distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for row, char_a in enumerate(a, 1):
        current = [row]
        for col, char_b in enumerate(b, 1):
            current.append(min(previous[col] + 1, current[-1] + 1,
                               previous[col - 1] + (char_a != char_b)))
        previous = current
    return previous[-1]

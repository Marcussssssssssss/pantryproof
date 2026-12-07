"""Associate repeated price-before-description rows with their own OCR operands."""

from dataclasses import dataclass
from decimal import Decimal
import re

from pipeline.baseline_b1 import _Line

from . import row_repair_candidates as base
from .row_repair_description_first import _barcode_is_supported
from .row_repair_hero_tiptop import BARCODE, MONEY, QUANTITY, candidate


_PRODUCER = "price-before-description"
_PREFIX = rf"(?P<quantity>{QUANTITY})\s*[*x×]\s*(?P<barcode>{BARCODE})"
_DETAIL = re.compile(
    rf"\s*{_PREFIX}\s+(?:(?P<unit_price>{MONEY})\s+)?(?P<line_total>{MONEY})(?:\s*[A-Z])?\s*",
    re.I,
)
_DETAIL_START = re.compile(rf"\s*{_PREFIX}(?=\s|$)", re.I)
_DISCOUNT = re.compile(rf"\s*(?:discount|(?:member|promo)\s+discount)\s*[:=]?\s*[-−]\s*(?P<amount>{MONEY})\s*",
                       re.I)
_MINIMUM_PAIRS = 3
_AMOUNT_TOLERANCE = Decimal("0.02")
_COLUMN_TOLERANCE_HEIGHTS = 1.5


@dataclass(frozen=True)
class PriceFirstRow:
    anchor: tuple[str, ...]
    numeric_line: _Line
    name_line: _Line
    end: int
    fields: dict[str, base.Candidate]


def _height(line: _Line) -> float:
    return line.bottom - line.top


def _safe(line: _Line) -> bool:
    return not line.ambiguous_cluster and not line.overlapping_order


def _name(line: _Line) -> bool:
    return _safe(line) and base._is_description(line) and not base._is_non_item(line.text)


def _money(value: str) -> Decimal:
    return Decimal(value.replace(",", ""))


def _attached_discount(lines, index, name, numeric_line, paid):
    if index >= len(lines):
        return None
    line = lines[index]
    match = _DISCOUNT.fullmatch(line.text)
    if not match or not _safe(line) or not base._same_item_block(name, line):
        return None
    refs = line.refs_for_span(*match.span("amount"))
    tolerance = _COLUMN_TOLERANCE_HEIGHTS * max(_height(line), _height(numeric_line))
    if not refs or abs(line.right_for(refs) - numeric_line.right_for(paid)) > tolerance:
        return None
    return _money(match["amount"]), refs


def _pair(lines, index, tokens):
    numeric, name = lines[index:index + 2]
    match = _DETAIL.fullmatch(numeric.text)
    if (match is None or not _barcode_is_supported(match["barcode"]) or not _safe(numeric)
            or not _name(name) or not base._same_item_block(numeric, name)):
        return None
    quantity, total = Decimal(match["quantity"]), _money(match["line_total"])
    if quantity <= 0 or total <= 0:
        return None
    paid = candidate(numeric, match["line_total"], match.span("line_total"), _PRODUCER, 0.84, tokens)
    amount_anchor = paid.token_ids
    end = name.index
    discount = _attached_discount(lines, end + 1, name, numeric, amount_anchor)
    if discount is not None:
        end += 1
    fields = {
        "description": base.Candidate(name.text.strip(), name.token_ids, _PRODUCER,
                                      base._confidence(name.token_ids, tokens), 0.82),
        "quantity": candidate(numeric, match["quantity"], match.span("quantity"), _PRODUCER, 0.84, tokens),
    }
    if explicit_unit := match["unit_price"]:
        gross_difference = quantity * _money(explicit_unit) - total
        if abs(gross_difference) <= _AMOUNT_TOLERANCE or (
            discount is not None and abs(gross_difference - discount[0]) <= _AMOUNT_TOLERANCE
        ):
            fields["unit_price"] = candidate(numeric, explicit_unit, match.span("unit_price"),
                                             _PRODUCER, 0.84, tokens)
    fields["line_total"] = paid
    return PriceFirstRow(amount_anchor, numeric, name, end, fields)


def _aligned(left, right):
    first, second = left.numeric_line, right.numeric_line
    tolerance = _COLUMN_TOLERANCE_HEIGHTS * max(_height(first), _height(second))
    return (
        abs(first.regions[0].left - second.regions[0].left) <= tolerance
        and abs(first.right_for(left.anchor) - second.right_for(right.anchor)) <= tolerance
        and abs(left.name_line.regions[0].left - right.name_line.regions[0].left) <= tolerance
    )


def _corroborated(run, lines):
    if len(run) < _MINIMUM_PAIRS:
        return False
    start, end = run[0].numeric_line.index, run[-1].end
    if start:
        prior = lines[start - 1]
        if _name(prior) and base._same_item_block(prior, run[0].numeric_line):
            return False
    # A dangling or damaged detail immediately after the final name also fits
    # the opposite orientation. Leave that block to the existing parser.
    if end + 1 < len(lines) and _DETAIL_START.match(lines[end + 1].text):
        return False
    return True


def iter_runs(lines, tokens, *, at_section_end):
    """Yield bounded adjacent runs whose ends rule out the opposite orientation."""
    boundary = next((line.index for line in lines if at_section_end(line)), len(lines))
    section = lines[:boundary]
    run = []
    index = 0
    while index + 1 < len(section):
        row = _pair(section, index, tokens)
        if row is None:
            index += 1
            continue
        if run and (run[-1].end + 1 != index or not _aligned(run[-1], row)):
            if _corroborated(run, section):
                yield tuple(run)
            run = []
        run.append(row)
        index = row.end + 1
    if _corroborated(run, section):
        yield tuple(run)

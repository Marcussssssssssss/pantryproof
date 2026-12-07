"""Source-backed item candidates for the FMH printed description-and-column layout."""

from decimal import Decimal
import re

from . import row_repair_candidates as base
from . import row_repair_marked_detail as detail
from .row_repair_support import _is_bilingual_continuation, _is_description, _same_item_block


PRODUCER = "fmh-column"
FAMILY = "fmhfrozenfoodssdnbhd"
DETAIL_HEADER = re.compile(r"^(?:QTY|QUANTITY)\b.*\bUOM\b.*\bRATE\b", re.I)
DESCRIPTION_HEADER = re.compile(r"^DESC(?:RIPTION)?\b.*\bPRICE\b.*\bAMOUNT\b", re.I)
SECTION_END = re.compile(r"^(?:total|rounded total|service charge|rounding adjustment|cash)\b", re.I)
POSITIVE_MONEY = r"\d+(?:,\d{3})*\.\d{2}"
DISCOUNT = rf"(?:[+-]?{POSITIVE_MONEY}|[+-]?\d{{1,3}}(?:\.\d{{1,2}})?\s*%|\({POSITIVE_MONEY}\))"
UNIT = r"(?:\d+(?:\.\d+)?\s*)?(?:BAG|BOT|BOX|BTI|BTL|CAN|CTN|EA|G|KG|L|ML|PACK|PCS?|PKT|ROLL|SET|TIN|UNITS?)\.?"
DETAIL = re.compile(
    rf"(?P<quantity>\d{{1,4}}(?:\.\d{{1,3}})?)\s+(?P<unit>{UNIT})\s+"
    rf"\d{{1,3}}(?:\.\d{{1,3}})?\s+\*?\s*(?P<price>{POSITIVE_MONEY})\s+"
    rf"(?:(?P<discount>{DISCOUNT})\s+)?(?P<amount>{POSITIVE_MONEY})",
    re.I,
)
_RECOVERY_DISCOUNT = rf"(?:[+-]?{detail.MONEY}|[+-]?\d{{1,3}}(?:\.\d{{1,2}})?\s*%|\({detail.MONEY}\))"
_EXTENDED_DETAIL = re.compile(
    rf"(?P<quantity>\d{{1,4}}(?:[.,]\d{{1,3}})?)\s+(?:{UNIT}|BT1\.?)\s+"
    rf"\d{{1,3}}(?:\.\d{{1,3}})?\s+(?:(?P<separator>[*\u3400-\u9fff])\s*)?"
    rf"(?P<price>{detail.MONEY})\s+(?:(?P<discount>{_RECOVERY_DISCOUNT})\s+)?(?P<amount>{detail.MONEY})",
    re.I,
)
_HAN_ONLY = re.compile(r"[\u3400-\u9fff\s（）()·.]+")
_RECOVERY_PRODUCER = "fmh-bilingual-detail"


def is_fmh(family, lines):
    """Require an FMH retailer profile or a matching printed header."""
    if base.compact(family).startswith(FAMILY):
        return True
    return any(base.compact(line.text).startswith(FAMILY) for line in lines[:7])


def _item_header(lines):
    for index, line in enumerate(lines):
        quantity_columns = DETAIL_HEADER.match(line.text)
        description_columns = any(
            DESCRIPTION_HEADER.match(previous.text) for previous in lines[max(0, index - 1):index + 1]
        )
        if quantity_columns and description_columns:
            return index
    return None


def _description_for(detail_index, lines, header_index):
    if detail_index <= header_index + 1:
        return None
    adjacent, detail = lines[detail_index - 1:detail_index + 1]
    if not _is_description(adjacent) or not _same_item_block(adjacent, detail):
        return None
    if detail_index >= header_index + 3:
        main = lines[detail_index - 2]
        if _is_bilingual_continuation(main, adjacent):
            return main
    return adjacent


def _candidate(role, value, line, span, tokens, specificity, discount=False):
    if role != "description" and base._valid_amount(role, value) is None:
        return None
    refs = line.refs_for_span(*span)
    if not refs or not set(refs) <= tokens.keys():
        return None
    return base.Candidate(
        value, refs, PRODUCER, base._confidence(refs, tokens), specificity,
        discount=float(discount),
    )


def iter_rows(family, lines, tokens):
    """Yield rows with printed quantity, price, and terminal amount evidence."""
    if not is_fmh(family, lines):
        return
    header_index = _item_header(lines)
    if header_index is None:
        return
    for index in range(header_index + 1, len(lines)):
        detail_line = lines[index]
        if SECTION_END.match(detail_line.text):
            break
        match = DETAIL.fullmatch(detail_line.text)
        if match is None:
            continue
        name_line = _description_for(index, lines, header_index)
        if name_line is None:
            continue
        name = _candidate(
            "description", name_line.text, name_line, (0, len(name_line.text)), tokens, 0.96,
        )
        discount = match["discount"]
        has_discount = discount is not None and Decimal(discount.strip("() %").replace(",", "")) != 0
        fields = {
            role: _candidate(role, match[group], detail_line, match.span(group), tokens, specificity, has_discount)
            for role, group, specificity in (
                ("quantity", "quantity", 0.91),
                ("unit_price", "price", 0.90),
                ("line_total", "amount", 0.96),
            )
        }
        if name is not None and fields["line_total"] is not None:
            fields["description"] = name
            yield PRODUCER, {role: value for role, value in fields.items() if value is not None}


def iter_recovered_rows(family, lines, tokens, *, at_section_end):
    """Recover strictly scoped FMH blocks that the frozen FMH grammar missed."""
    if not is_fmh(family, lines) or (header := _item_header(lines)) is None:
        return
    for index in range(header + 2, len(lines)):
        line = lines[index]
        if at_section_end(line) or SECTION_END.match(line.text):
            break
        match = _EXTENDED_DETAIL.fullmatch(line.text)
        if match is None or line.ambiguous_cluster:
            continue
        if DETAIL.fullmatch(line.text) and _description_for(index, lines, header) is not None:
            continue
        if not detail.ordered_spans(line, [match.span(key) for key in ("quantity", "price", "amount")]):
            continue
        previous = lines[index - 1]
        if not _is_description(previous) or not detail.nearby(previous, line):
            continue
        bilingual = bool(_HAN_ONLY.fullmatch(previous.text))
        if bilingual:
            if index < header + 3 or not _is_bilingual_continuation(lines[index - 2], previous):
                continue
            name = lines[index - 2]
        else:
            # A noisy separator or overlapping columns require the independent
            # bilingual layout witness before relaxing the original grammar.
            if line.overlapping_order or (match["separator"] and match["separator"] != "*"):
                continue
            name = previous
        if name.ambiguous_cluster or name.overlapping_order or base._is_non_item(name.text):
            continue
        qty = match["quantity"].replace(",", ".")
        price, paid = detail.money(match["price"]), detail.money(match["amount"])
        raw_discount = match["discount"]
        discount = Decimal(0)
        if raw_discount:
            rate = Decimal(raw_discount.strip("()% ").replace(",", ""))
            discount = (Decimal(qty) * price * abs(rate) / 100
                        if "%" in raw_discount else abs(rate))
        if not detail.agrees(Decimal(qty), price, paid, discount):
            continue
        fields = {
            "description": detail.candidate(name, (0, len(name.text)), name.text, "description", tokens,
                                            producer=_RECOVERY_PRODUCER),
            **{role: detail.candidate(line, match.span(key), value, role, tokens, producer=_RECOVERY_PRODUCER)
               for role, key, value in (("quantity", "quantity", qty), ("unit_price", "price", match["price"]),
                                        ("line_total", "amount", match["amount"]))},
        }
        if all(field is not None for field in fields.values()):
            yield detail.DetailRow(name.index, fields, frozenset(line.token_ids))

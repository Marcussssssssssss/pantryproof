"""Source-bound generic reconstruction for explicitly marked item details."""

from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal
import re

from . import row_repair_candidates as base


MONEY = r"(?:\d{1,12}|\d{1,3}(?:,\d{3}){1,3})\.\d{2}"
QTY = r"\d{1,5}(?:\.\d{1,4})?"
CENT = Decimal("0.01")
PRODUCER = "marked-item-detail"
_CURRENCY = r"(?:(?:RM|MYR)\s*)?"
_TAX = r"(?:\d{1,2}(?:\.\d{1,2})?\s*%\s+)?"
_MARK = r"(?:(?:\(Q\d{1,2}\)\s*)?@|(?:QTY|QUANTITY|WEIGHT)\s*[:=]?\s*)"
_WEIGHT = r"(?:kg|g|lb)\.?(?=\s|$)"
_DETAIL = re.compile(
    rf"{_TAX}(?:{_MARK}(?P<label_quantity>{QTY})(?:\s+{_WEIGHT})?"
    rf"|(?P<weight_quantity>{QTY})\s*{_WEIGHT}"
    rf"|(?P<times_quantity>{QTY})\s*[x×*])"
    rf"\s*(?:(?:UNIT\s+PRICE|PRICE\s+EACH|U/P)\s*[:=]?\s*)?"
    rf"{_CURRENCY}(?P<price>{MONEY})"
    rf"(?:\s+(?:(?P<discount>{MONEY})\s+)?(?:(?:PAID|LINE\s+TOTAL)\s*[:=]?\s*)?"
    rf"{_CURRENCY}(?P<paid>{MONEY})(?:\s*[PTSZ])?)?",
    re.I,
)
_QTY_AND_PAID = re.compile(
    rf"{_TAX}{_MARK}(?P<quantity>{QTY})(?:\s+{_WEIGHT})?\s+"
    rf"(?:PAID|LINE\s+TOTAL)\s*[:=]?\s*{_CURRENCY}(?P<paid>{MONEY})",
    re.I,
)
_INLINE_PAID = re.compile(rf"(?P<name>.+?)(?:\s+(?:RM|MYR))?\s+(?P<paid>{MONEY})(?:\s*[PTSZ])?", re.I)
_COLUMN_HEADER = re.compile(r"^(?:DESC(?:RIPTION)?|ITEMS?)\s+.*(?:PRICE|RATE).*\b(?:AMOUNT|AMO|TOTAL)\b", re.I)
_LABELS = re.compile(r"^(?:discount|rebate|promo(?:tion)?|member|voucher|tax|price|rate|qty|quantity|weight|unit price)\b", re.I)
_AMOUNT_ONLY = re.compile(rf"{_CURRENCY}(?P<paid>{MONEY})(?:\s*[PTSZ])?", re.I)
_TAX_REGISTRATION = re.compile(r"^(?:(?:sales?\s+)?tax\s+id|(?:gst|sst)\s+reg(?:istration)?)\s*:\s*[\w-]+$", re.I)


@dataclass(frozen=True)
class DetailRow:
    position: int
    fields: dict[str, base.Candidate]
    detail_tokens: frozenset[str]
    fill_only: bool = False


def money(text):
    return Decimal(text.replace(",", ""))


def agrees(quantity, unit, paid, discount=Decimal(0)):
    return quantity > 0 and unit > 0 and paid > 0 and (
        quantity * unit - discount
    ).quantize(CENT, rounding=ROUND_HALF_UP) == paid


def candidate(line, span, value, role, tokens, *, producer=PRODUCER):
    refs = line.refs_for_span(*span)
    if not refs or not set(refs) <= tokens.keys():
        return None
    if role != "description" and base._valid_amount(role, value) is None:
        return None
    return base.Candidate(value, refs, producer, base._confidence(refs, tokens), 0.90)


def span_box(line, span):
    start, end = span
    regions = [region for a, b, region in line.spans if a < end and start < b]
    return min(r.left for r in regions), max(r.right for r in regions)


def ordered_spans(line, spans):
    """Allow several roles in one OCR token, or independently ordered token regions."""
    refs = [set(line.refs_for_span(*span)) for span in spans]
    if not all(refs):
        return False
    for i in range(len(refs) - 1):
        a, b = refs[i:i + 2]
        if a == b and len(a) == 1:
            continue
        if a & b or span_box(line, spans[i])[1] > span_box(line, spans[i + 1])[0] + 0.15 * (line.bottom - line.top):
            return False
    return True


def nearby(first, second):
    height = max(first.bottom - first.top, second.bottom - second.top)
    return (0 < second.center_y - first.center_y <= 1.55 * height
            and abs(first.regions[0].left - second.regions[0].left) <= 2.0 * height)


def _header(lines, index):
    return next((line for line in reversed(lines[max(0, index - 12):index])
                 if _COLUMN_HEADER.match(line.text)), None)


def _description(line):
    return (not line.ambiguous_cluster and not line.overlapping_order
            and not _LABELS.match(line.text) and not _COLUMN_HEADER.match(line.text)
            and not _DETAIL.fullmatch(line.text) and not _QTY_AND_PAID.fullmatch(line.text)
            and base._is_description(line) and not base._is_non_item(line.text))


def _adjacent_paid(line, following, header):
    if header is None or (match := _AMOUNT_ONLY.fullmatch(following.text)) is None:
        return None
    height = max(line.bottom - line.top, following.bottom - following.top)
    left, right = span_box(following, match.span("paid"))
    if (0 < following.center_y - line.center_y <= 0.75 * height
            and line.regions[-1].right < left
            and abs(right - header.regions[-1].right) <= 1.9 * height):
        return match
    return None


def _extended_quantity(line, following, qty_span, qty, price, paid, discount):
    if following is None or not re.fullmatch(r"\d", following.text) or "." not in qty:
        return None
    left, right = span_box(line, qty_span)
    height = max(line.bottom - line.top, following.bottom - following.top)
    digit = following.regions[0]
    if (not following.ambiguous_cluster and not following.overlapping_order
            and 0 < following.center_y - line.center_y <= 1.55 * height
            and left <= digit.left and abs(right - digit.right) <= 0.22 * height
            and agrees(Decimal(qty + following.text), price, paid, discount)):
        return qty + following.text
    return None


def iter_rows(lines, tokens, *, at_section_end):
    """Emit marked rows or offer a printed unit price to an existing inline purchase."""
    for index, line in enumerate(lines):
        if at_section_end(line):
            # A printed registration identifier above the product columns is
            # not the tax-summary section of the receipt.
            if _TAX_REGISTRATION.fullmatch(line.text) and any(
                _COLUMN_HEADER.match(item.text) for item in lines[index + 1:index + 4]
            ):
                continue
            break
        if index == 0:
            continue
        match = _DETAIL.fullmatch(line.text) or _QTY_AND_PAID.fullmatch(line.text)
        if match is None:
            continue
        prior = lines[index - 1]
        if not nearby(prior, line):
            continue
        named = match.groupdict()
        qty_key = next(key for key, value in named.items() if key.endswith("quantity") and value is not None)
        qty = match[qty_key]
        price = money(named["price"]) if named.get("price") else None
        paid_match, paid_line = match, line
        inline = None
        following = lines[index + 1] if index + 1 < len(lines) and not at_section_end(lines[index + 1]) else None
        header = _header(lines, index)
        if not named.get("paid"):
            if following and (split := _adjacent_paid(line, following, header)):
                paid_match, paid_line = split, following
            elif not prior.ambiguous_cluster and not prior.overlapping_order:
                inline = _INLINE_PAID.fullmatch(prior.text)
                if inline is None or base._is_non_item(inline["name"]) or not any(c.isalpha() for c in inline["name"]):
                    continue
                paid_match, paid_line = inline, prior
            else:
                continue
        if inline is None and not _description(prior):
            continue
        if line.ambiguous_cluster and paid_line is line:
            continue
        spans = [match.span(key) for key in (qty_key, "price", "discount", "paid") if named.get(key)]
        if not ordered_spans(line, spans):
            continue
        paid = money(paid_match["paid"])
        discount = money(named["discount"]) if named.get("discount") else Decimal(0)
        if named.get("discount") and (header is None or not re.search(r"\bdisc", header.text, re.I)):
            continue
        if paid <= 0 or Decimal(qty) <= 0:
            continue
        extension = (_extended_quantity(line, following, match.span(qty_key), qty, price, paid, discount)
                     if price is not None and following is not paid_line and named.get("paid") else None)
        consistent = price is None or agrees(Decimal(extension or qty), price, paid, discount)
        if not consistent:
            # An explicit multiplier can establish a printed unit price even
            # when its quantity is damaged. Require an existing paid anchor.
            if (inline is None or qty_key != "times_quantity" or price is None or price <= 0
                    or paid % price != 0 or not re.search(r"\b(?:RM|MYR)\b", line.text, re.I)):
                continue
        name = inline["name"] if inline else prior.text
        name_span = inline.span("name") if inline else (0, len(prior.text))
        fields = {
            "description": candidate(prior, name_span, name, "description", tokens),
            "line_total": candidate(paid_line, paid_match.span("paid"), paid_match["paid"], "line_total", tokens),
        }
        if named.get("price"):
            fields["unit_price"] = candidate(line, match.span("price"), named["price"], "unit_price", tokens)
        if consistent:
            quantity = candidate(line, match.span(qty_key), extension or qty, "quantity", tokens)
            if extension and quantity and set(following.token_ids) <= tokens.keys():
                refs = tuple(sorted(set(quantity.token_ids + following.token_ids)))
                quantity = replace(quantity, token_ids=refs, confidence=base._confidence(refs, tokens))
            fields["quantity"] = quantity
        if all(field is not None for field in fields.values()):
            owned = set(line.token_ids) | set(paid_line.token_ids)
            if extension:
                owned.update(following.token_ids)
            yield DetailRow(prior.index, fields, frozenset(owned), fill_only=inline is not None)

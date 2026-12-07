"""Recover description-first rows from repeated barcode-led receipt details."""

from dataclasses import dataclass, replace
from decimal import Decimal
import re

from pipeline.baseline_b1 import _Line

from . import row_repair_candidates as base
from . import row_repair_hero_tiptop as detail_parser


_MONEY = detail_parser.MONEY
_QUANTITY = detail_parser.QUANTITY
_PROMOTION = re.compile(
    rf"\s*(?:memb(?:er)?(?:\s+price)?|promo(?:tional)?(?:\s+price)?)\s+"
    rf"(?P<price>{_MONEY})\s+[-−]?\s*(?P<discount>{_MONEY})\s*[*x×]\s*"
    rf"(?P<quantity>{_QUANTITY})\s*",
    re.I,
)
_PROMOTION_LABEL = re.compile(r"\s*(?:memb(?:er)?|discount|promo(?:tional)?)\b", re.I)
_DAMAGED_DETAIL_PREFIX = re.compile(rf"\s*(?P<barcode>{detail_parser.BARCODE})\s+\d{{3,7}}[-−]\d{{1,3}}\s*")
_AMOUNT_ONLY = re.compile(rf"\s*(?P<line_total>{_MONEY})\s*")
_CENT_TOLERANCE = Decimal("0.02")
_NEIGHBOURHOOD = 8
_COLUMN_TOLERANCE_HEIGHTS = 1.5


@dataclass(frozen=True)
class _Detail:
    index: int
    end: int
    barcode_group: str
    fields: dict[str, base.Candidate]
    barcode_left: float
    paid_right: float
    height: float


def _height(line: _Line) -> float:
    return line.bottom - line.top


def _safe(line: _Line) -> bool:
    return not line.ambiguous_cluster and not line.overlapping_order


def _barcode_is_supported(value: str) -> bool:
    if len(value) == 18:
        # Preserve the existing scale-label family, which uses an internal code.
        return value.startswith("20")
    return sum(int(digit) * (1 if index % 2 == 0 else 3)
               for index, digit in enumerate(reversed(value))) % 10 == 0


def _split_amount(detail: _Line, amount: _Line) -> bool:
    # Two visual lines may come from one numeric band when the paid amount is
    # independently boxed. Accept only complementary left and right spans.
    height = max(_height(detail), _height(amount))
    return (
        not detail.overlapping_order and not amount.overlapping_order
        and abs(amount.center_y - detail.center_y) <= 0.45 * height
        and detail.regions[-1].right < amount.regions[0].left
        and detail.bottom > amount.top and amount.bottom > detail.top
    )


def _amount(value: str) -> Decimal:
    return Decimal(value.replace(",", ""))


def _promotion_end(lines, end, paid, unit_price, quantity, *, required):
    if unit_price is not None and abs(unit_price * quantity - paid) <= _CENT_TOLERANCE:
        return end
    if not required:
        return end
    if end + 1 == len(lines):
        return None
    promo = lines[end + 1]
    if not _safe(promo) or not 0 < promo.center_y - lines[end].center_y <= 1.4 * max(
        _height(promo), _height(lines[end]),
    ):
        return None
    match = _PROMOTION.fullmatch(promo.text)
    if match is None:
        return None
    count = Decimal(match["quantity"])
    member_price = _amount(match["price"])
    if abs(member_price * count - paid) > _CENT_TOLERANCE:
        return None
    if quantity is not None and (count != quantity or abs(
        (member_price + _amount(match["discount"])) * count - unit_price * quantity
    ) > _CENT_TOLERANCE):
        return None
    return end + 1


def _value(line, role, match, tokens, specificity=0.84):
    return detail_parser.candidate(line, match[role], match.span(role),
                                   "description-first-barcode", specificity, tokens)


def _read_detail(lines, index, tokens):
    line = lines[index]
    match = detail_parser.parse_detail("myhero", line.text) if _safe(line) else None
    end = index
    amount_line = line
    paid_match = match
    damaged = False
    if match is None:
        if index + 1 == len(lines):
            return None
        amount_line = lines[index + 1]
        paid_match = _AMOUNT_ONLY.fullmatch(amount_line.text)
        if paid_match is None or not _split_amount(line, amount_line):
            return None
        match = detail_parser.parse_detail("myhero", f"{line.text} {amount_line.text}")
        if match is None:
            match = _DAMAGED_DETAIL_PREFIX.fullmatch(line.text)
            damaged = match is not None
        end = index + 1
    if match is None or not _barcode_is_supported(match["barcode"]):
        return None

    numbers = match.groupdict()
    quantity = Decimal(numbers["quantity"]) if numbers.get("quantity") is not None else None
    unit_price = _amount(numbers["unit_price"]) if numbers.get("unit_price") is not None else None
    paid = _amount(paid_match["line_total"])
    if paid <= 0 or quantity is not None and quantity <= 0:
        return None
    end = _promotion_end(lines, end, paid, unit_price, quantity, required=damaged or quantity is not None)
    if end is None:
        return None

    fields = {"line_total": _value(amount_line, "line_total", paid_match, tokens)}
    if quantity is not None:
        fields["quantity"] = _value(line, "quantity", match, tokens)
        fields["unit_price"] = _value(line, "unit_price", match, tokens)
    if not all(value.token_ids for value in fields.values()):
        return None
    return _Detail(index, end, detail_parser.barcode_group(match), fields, line.regions[0].left,
                   amount_line.right_for(fields["line_total"].token_ids), _height(line))


def _is_name(line):
    return (_safe(line) and not _PROMOTION_LABEL.match(line.text)
            and base._is_description(line) and not base._is_non_item(line.text))


def _wraps(previous, following):
    if not base._same_item_block(previous, following):
        return False
    # A dangling phrase or indented continuation can establish wrapping; two
    # adjacent independent descriptions must not be joined on proximity alone.
    text = previous.text.rstrip()
    indent = following.regions[0].left - previous.regions[0].left
    return (text.count("(") > text.count(")") or text.endswith(("-", "/"))
            or indent >= 0.5 * max(_height(previous), _height(following)))


def _name_lines(lines, detail, previous):
    if detail.index == 0:
        return ()
    prior = lines[detail.index - 1]
    numeric_line = lines[detail.index]
    # Ambiguity at the validated complementary split is confined to the two
    # operand spans. All other line-overlap checks in the name binding remain.
    if not base._same_item_block(prior, replace(numeric_line, ambiguous_cluster=False)):
        return ()
    if previous is not None:
        earlier, names = previous
        if detail.index == earlier.end + 1 and _same_columns(earlier, detail):
            return names if earlier.barcode_group == detail.barcode_group else ()
    if not _is_name(prior):
        return ()
    if detail.index > 1:
        earlier = lines[detail.index - 2]
        if _is_name(earlier) and base._same_item_block(earlier, prior):
            return (earlier, prior) if _wraps(earlier, prior) else ()
    return (prior,)


def _same_columns(left, right):
    tolerance = _COLUMN_TOLERANCE_HEIGHTS * max(left.height, right.height)
    return (abs(left.index - right.index) <= _NEIGHBOURHOOD
            and abs(left.barcode_left - right.barcode_left) <= tolerance
            and abs(left.paid_right - right.paid_right) <= tolerance)


def iter_rows(lines, tokens, *, at_section_end):
    """Yield rows when at least two independent paid anchors support the layout."""
    pairs = []
    previous = None
    index = 0
    while index < len(lines):
        if at_section_end(lines[index]):
            break
        detail = _read_detail(lines, index, tokens)
        if detail is None:
            index += 1
            continue
        names = _name_lines(lines, detail, previous)
        if names:
            pairs.append((detail, names))
            previous = (detail, names)
        else:
            previous = None
        index = detail.end + 1

    for i, (detail, names) in enumerate(pairs):
        nearby = pairs[max(0, i - 1):i] + pairs[i + 1:i + 2]
        if not any(_same_columns(detail, other) and
                   set(detail.fields["line_total"].token_ids).isdisjoint(other.fields["line_total"].token_ids)
                   for other, _ in nearby):
            continue
        name_refs = tuple(sorted({token for line in names for token in line.token_ids}))
        name = base.Candidate(" ".join(line.text.strip() for line in names), name_refs,
                              "description-first-barcode", base._confidence(name_refs, tokens), 0.82)
        yield detail.index, {"description": name, **detail.fields}

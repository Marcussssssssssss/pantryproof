"""My Hero and Tip Top purchase row candidates from fitting-receipt layouts."""

import re
from decimal import Decimal

from . import row_repair_candidates as base


MONEY = r"\d+(?:,\d{3})*\.\d{2}"
QUANTITY = r"[1-9][0-9]{0,2}(?:\.[0-9]{1,3})?|0\.[0-9]{1,3}"
BARCODE = r"\d{12,14}|20\d{16}"
HERO_DETAIL = re.compile(
    rf"\s*(?P<barcode>{BARCODE})\s+(?P<unit_price>{MONEY})\s*[*x×]\s*"
    rf"(?P<quantity>{QUANTITY})\s+(?P<line_total>{MONEY})\s*",
    re.IGNORECASE,
)
HERO_DETAIL_WITH_UNCLEAR_MULTIPLIER = re.compile(
    rf"\s*(?P<barcode>{BARCODE})\s+{MONEY}(?:\s*-\s*)?[0-9]{{1,3}}"
    rf"\s+(?P<line_total>{MONEY})\s*",
)
TIP_TOP_DETAIL = re.compile(
    rf"\s*\d{{1,2}}(?:\.\d+)?\s*%\s+@\s*(?P<quantity>{QUANTITY})\s+"
    rf"(?P<unit_price>{MONEY})\s+(?P<line_total>{MONEY})(?:\s+P)?\s*",
    re.IGNORECASE,
)
TIP_TOP_ITEM_HEADER = re.compile(r"\s*description\s+(?:qty|quantity)\s+price\s+amount\s*", re.IGNORECASE)
ITEM_SECTION_END = re.compile(
    r"\s*(?:sub[ -]*tota[il!]|(?:net\s+|grand\s+|rounded\s+)?tota[il!]|"
    r"rounding|cash|change|sales?\s+tax|payment|thank\s+you)(?=$|\b|\s)",
    re.IGNORECASE,
)


def parse_detail(family, text):
    if family == "myhero":
        return HERO_DETAIL.fullmatch(text) or HERO_DETAIL_WITH_UNCLEAR_MULTIPLIER.fullmatch(text)
    return TIP_TOP_DETAIL.fullmatch(text)


def barcode_group(match):
    barcode = match["barcode"]
    # My Hero encodes the same loose produce in consecutive 18-digit scale codes.
    return barcode[:7] if len(barcode) == 18 and barcode.startswith("20") else barcode


def candidate(line, value, span, producer, specificity, tokens):
    references = line.refs_for_span(*span)
    return base.Candidate(value, references, producer, base._confidence(references, tokens), specificity)


def iter_rows(family, lines, tokens):
    """Yield candidates with literal field spans and a distinct terminal amount anchor."""
    family = re.sub(r"[^a-z]", "", family.casefold())
    family = {
        "myherohypermarket": "myhero", "myherohypermarketsdnbhd": "myhero",
        "tiptopmeat": "tiptop", "tiptopmeatsdnbhd": "tiptop",
    }.get(family, family)
    if family not in {"myhero", "tiptop"}:
        return
    producer = "my-hero-detail" if family == "myhero" else "tip-top-detail"
    in_items = family == "myhero"
    previous_detail = None

    for index, line in enumerate(lines):
        if not in_items:
            in_items = bool(TIP_TOP_ITEM_HEADER.fullmatch(line.text))
            continue
        if ITEM_SECTION_END.match(line.text) or base.SECTION_END.match(line.text.lstrip()):
            break
        match = parse_detail(family, line.text)
        if not match or not index or line.ambiguous_cluster or line.overlapping_order:
            previous_detail = None
            continue

        prior_line = lines[index - 1]
        product_barcode = barcode_group(match) if family == "myhero" else None
        if not base._same_item_block(prior_line, line):
            previous_detail = None
            continue
        if base._is_description(prior_line) and not base._is_non_item(prior_line.text):
            description_line = prior_line
        elif (product_barcode is not None and previous_detail is not None
              and previous_detail[0] == product_barcode):
            description_line = previous_detail[1]
        else:
            previous_detail = None
            continue

        literal = description_line.text.strip()
        description_span = (len(description_line.text) - len(description_line.text.lstrip()),
                            len(description_line.text.rstrip()))
        fields = {"description": candidate(description_line, literal, description_span, producer, 0.82, tokens)}
        parsed = match.groupdict()
        for role in ("quantity", "unit_price", "line_total"):
            value = parsed.get(role)
            if value is not None and (role != "quantity" or Decimal(value) > 0):
                fields[role] = candidate(line, value, match.span(role), producer, 0.84, tokens)
        if all(field.token_ids for field in fields.values()):
            yield producer, fields
            previous_detail = (product_barcode, description_line)

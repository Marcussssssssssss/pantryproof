"""Candidate generation and scoring features used by the evaluated row-repair pipeline."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from math import log
import re

from pipeline.baseline_b1 import _AMOUNT, _extract_store, _reading_order_lines
from pipeline.baseline_b3 import parse_money, parse_positive_quantity
from .row_repair_dates import purchase_date_candidates, select_purchase_date
from .row_repair_support import (
    _DETAIL, _FINANCIAL_SUMMARY, _ITEM_COUNT_TOTAL, _edit_distance, _is_description,
    _same_item_block, _total_candidates, normalize_description,
)


VERSION = "pantryproof-proposed-v2-r1"
HEADERS = ("store_name", "purchase_date", "receipt_total")
ITEMS = ("description", "quantity", "unit_price", "line_total")
FEATURES = (
    "date", "store", "money", "description", "quantity", "ocr_confidence", "source_agreement",
    "specificity", "retailer_geometry", "literal", "vocabulary_similarity", "code_match",
    "arithmetic_agreement", "discount_evidence", "price_plausibility", "price_available",
)
FOOTER = re.compile(
    r"^(?:sub[\s-]*total|(?:net|grand|rounded|final)\s+total|total(?:\s+to\s+pay)?|"
    r"total\s+(?:item|qty|saving)s?|change(?:\s+due)?|rounding(?:\s+adjustment)?|"
    r"cash(?:\s+(?:tendered|change|payment))?|(?:mastercard|visa|shopeepay|tngwallet|touch.?n.?go)|"
    r"(?:sales|service)\s+tax(?:\s+(?:summary|charged))?|(?:tax|gst|sst)\s+summary|"
    r"tender|payment|total\s+paid|balance\s+due|discount|voucher|auth\s+code|"
    r"member(?:ship)?\s*(?:id|no|points)|loyalty|points\s+earned|thank\s+you|"
    r"invoice\s*(?:no|number)|cashier|receipt\s*no)"
    r"(?=$|[\s:(=])",
    re.I,
)
CODE = re.compile(r"(?<![0-9])[0-9]{12,14}(?![0-9])")
PACKAGE = re.compile(r"\d+(?:[.,]\d+)?(?:\s*[*x×]\s*\d+(?:[.,]\d+)?|\s*(?:kg|g|ml|l|pcs))", re.I)
CURRENCY_TAIL = re.compile(r"\s+(?:RM|MYR)$", re.I)
ALT_SOURCES = ("ocr-layout", "ocr-continuation", "frozen_b3")
ROW_AMOUNT = re.compile(rf"(?<![\w.])(?P<amount>{_AMOUNT})(?![\w.])", re.I)
END_ROW_AMOUNT = re.compile(r"[\s*#]*(?:[A-Z]{1,2})?[\s*#]*$", re.I)
ROW_QUANTITY = re.compile(r"(?<!\S)(?P<quantity>[0-9]{1,3}(?:\.[0-9]{1,3})?)\s*(?:[x×@]|PCS?\b|KG\s*@)\s*$",re.I)
LEADING_CODE = re.compile(r"^(?:[0-9]{6,22}|[A-Z]{1,3}[0-9]{6,14})\s+")
SECTION_END = re.compile(r"^(?:sub[\s-]*total|(?:net\s+|grand\s+)?total|rounding|amount\s+due|balance\s+due|payment|cash\s+tendered)\b",re.I)


def normalized(text):
    return normalize_description(text) if text and text.strip() else ""


def compact(text):
    return "".join(c for c in normalized(text) if c.isalnum())


@dataclass(frozen=True)
class Candidate:
    value: str
    token_ids: tuple[str, ...]
    producer: str
    confidence: float = 0.0
    specificity: float = 0.0
    geometry: float = 0.0
    literal: float = 1.0
    similarity: float = 0.0
    code_match: float = 0.0
    arithmetic: float = 0.0
    discount: float = 0.0
    price: float = 0.0
    price_available: float = 0.0


def vector(role, candidate, alternatives):
    agreement = len({item.producer for item in alternatives
                     if normalized(item.value) == normalized(candidate.value)}) / len(ALT_SOURCES)
    return (
        1.0, float(role == "purchase_date"), float(role == "store_name"),
        float(role in {"unit_price", "line_total", "receipt_total"}), float(role == "description"),
        float(role == "quantity"), candidate.confidence, agreement, candidate.specificity,
        candidate.geometry, candidate.literal, candidate.similarity, candidate.code_match,
        candidate.arithmetic, candidate.discount, candidate.price, candidate.price_available,
    )


def _confidence(token_ids, tokens):
    values = [tokens[k].raw_confidence for k in token_ids if tokens[k].raw_confidence is not None]
    return sum(values) / len(values) if values else 0.0


def _field(record, tokens, producer, specificity=0.65):
    if not record or record["status"] != "EXTRACTED" or not record["value"]:
        return None
    refs = tuple(record["source_token_ids"])
    if not refs or not set(refs) <= tokens.keys():
        raise ValueError("Candidate value does not bind to this receipt's OCR tokens.")
    return Candidate(record["value"], refs, producer, _confidence(refs, tokens), specificity)


def _valid_amount(role, raw):
    return (parse_positive_quantity(raw).decimal_value if role == "quantity"
            else parse_money(raw).decimal_value)


def _pick_store(source, source_maps, lines, tokens, resources, *, use_resources):
    candidates = []
    for producer, prediction in source_maps.items():
        for f in prediction["receipt_fields"]:
            if f["field_name"] == "STORE_NAME":
                evidence = _field(f, tokens, producer, 0.66 if producer == "crossline" else 0.60)
                if evidence is not None:
                    candidates.append(evidence)
    literal = _extract_store(source.receipt_id, lines)
    if literal.value and literal.source_token_ids:
        candidates.append(Candidate(literal.value, literal.source_token_ids, "header-span",
                                    _confidence(literal.source_token_ids, tokens), 0.72))
    if use_resources:
        names = resources["store_names"]
        aliases = resources["store_aliases"]
        for line in lines[:8]:
            text = compact(line.text)
            if len(text) < 6:
                continue
            candidate_names = {aliases[text]} if text in aliases else set()
            candidate_names.update(value for spelling, value in names.items() if len(spelling) >= 9
                                   and (text.startswith(spelling) or spelling.startswith(text))
                                   and len(spelling) / max(1, len(text)) > 0.53)
            if len(candidate_names) == 1:
                value, = candidate_names
                candidates.append(Candidate(value, line.token_ids, "retailer-header",
                                            _confidence(line.token_ids, tokens), 0.90, literal=0.0))
    return candidates


def _dates(source, retailer, lines, tokens, source_maps):
    candidates = []
    date_pool = purchase_date_candidates(source, retailer_profile=retailer)
    selected = select_purchase_date(date_pool)
    if selected is not None:
        for date in date_pool:
            ids = date.source_token_ids
            specificity = 0.95 if date.value == selected.value else 0.82 - 0.01 * (selected.priority-date.priority)
            candidates.append(Candidate(date.value, ids, "purchase-date-geometry",
                                        _confidence(ids, tokens), specificity))
    for producer, prediction in source_maps.items():
        for field in prediction["receipt_fields"]:
            if field["field_name"] == "PURCHASE_DATE":
                value = _field(field, tokens, producer)
                if value:
                    candidates.append(value)
    return candidates


def _totals(source_maps, lines, tokens):
    values = []
    for producer, prediction in source_maps.items():
        for field in prediction["receipt_fields"]:
            if field["field_name"] == "RECEIPT_TOTAL":
                item = _field(field, tokens, producer, 0.61)
                if item is not None and _valid_amount("receipt_total", item.value) is not None:
                    values.append(item)
    offered = _total_candidates(lines)
    levels = sorted({c.priority for c in offered}, reverse=True)
    if levels:
        top = [c for c in offered if c.priority == levels[0]]
        if len({_valid_amount("receipt_total", c.value) for c in top}) == 1:
            for c in top[:1]:
                if _valid_amount("receipt_total", c.value) is not None:
                    values.append(Candidate(c.value, c.references, "payable-layout",
                                            _confidence(c.references, tokens), 0.90))
    return values


def _is_non_item(text):
    return bool(FOOTER.match(text) or _FINANCIAL_SUMMARY.fullmatch(text) or _ITEM_COUNT_TOTAL.fullmatch(text))


def _ocr_item_rows(lines, tokens):
    """Propose rows from aligned numeric columns and adjacent description spans."""
    priced = []
    for line in lines:
        if line.ambiguous_cluster or line.overlapping_order:
            continue
        if line.normalized_center_y > 0.23 and SECTION_END.match(line.text):
            break
        if line.normalized_center_y < 0.08 or _is_non_item(line.text):
            continue
        amounts = list(ROW_AMOUNT.finditer(line.text))
        if not amounts or not END_ROW_AMOUNT.fullmatch(line.text[amounts[-1].end():]):
            continue
        priced.append((line, amounts))
    for line, amounts in priced:
        last = amounts[-1]
        amount_ids = line.refs_for_span(*last.span("amount"))
        right = line.right_for(amount_ids)
        aligned = sum(
            abs(line.index - other.index) <= 7
            and abs(other.right_for(other.refs_for_span(*matches[-1].span("amount"))) - right)
            <= 1.5 * max(line.bottom-line.top, other.bottom-other.top)
            for other, matches in priced
        )
        detail = _DETAIL.fullmatch(line.text)
        begin, end = 0, amounts[-2].start() if len(amounts) >= 2 else last.start()
        prefix = line.text[:end].rstrip()
        quantity = ROW_QUANTITY.search(prefix)
        if quantity:
            end = quantity.start()
        code = LEADING_CODE.match(prefix)
        if code:
            begin = code.end()
        desc_line = line
        if detail or (sum(c.isalpha() for c in line.text[begin:end]) < 3 and code):
            if not line.index:
                continue
            desc_line = lines[line.index-1]
            if not _is_description(desc_line) or not _same_item_block(desc_line,line):
                continue
            begin, end = 0, len(desc_line.text)
        description = line.text[begin:end] if desc_line is line else desc_line.text[begin:end]
        description = description.strip(" :;-")
        if sum(c.isalpha() for c in description) < 3 or _is_non_item(description):
            continue
        if re.search(r"\b(?:reg\s*no|tel\s*no|invoice|receipt|tax\s*id|address|jalan|selamat|savings?)\b", description, re.I):
            continue
        if aligned < 2 and not (detail or quantity or len(amounts) >= 2 or code):
            continue
        producer = "ocr-continuation" if desc_line is not line else "ocr-layout"
        def span(key, value, source, bounds, specificity):
            references = source.refs_for_span(*bounds)
            candidates[key] = Candidate(value,references,producer,_confidence(references,tokens),specificity)
        candidates = {}
        span("description",description,desc_line,(begin,end),0.74 if aligned>=2 else 0.62)
        span("line_total",last["amount"],line,last.span("amount"),0.77)
        if detail:
            span("quantity",detail["quantity"],line,detail.span("quantity"),0.80)
            if detail["second"]:
                span("unit_price",detail["first"],line,detail.span("first"),0.76)
        elif quantity:
            span("quantity",quantity["quantity"],line,quantity.span("quantity"),0.76)
        if "unit_price" not in candidates and len(amounts)>=2:
            price=amounts[-2]
            span("unit_price",price["amount"],line,price.span("amount"),0.63)
        yield producer, candidates


def _row_groups(source_maps, tokens, line_ids, lines, *, reconstruct=True):
    groups = []
    def donors():
        if reconstruct:
            yield from _ocr_item_rows(lines, tokens)
        for raw in source_maps["frozen_b3"]["rows"]:
            candidates = {}
            for field in raw["fields"]:
                actual = {"ITEM_DESCRIPTION": "description", "QUANTITY": "quantity",
                          "UNIT_PRICE": "unit_price", "LINE_TOTAL": "line_total"}[field["field_name"]]
                item = _field(field, tokens, "frozen_b3", 0.58)
                if item is not None:
                    candidates[actual] = item
            yield "frozen_b3", candidates
    for producer, candidates in donors():
            name = candidates.get("description")
            amount = candidates.get("line_total")
            if name is None or amount is None or _is_non_item(name.value) or (
                sum(c.isalpha() for c in name.value) < 3 or _valid_amount("line_total", amount.value) is None
            ):
                continue
            for key in ("quantity", "unit_price"):
                if key in candidates and _valid_amount(key, candidates[key].value) is None:
                    del candidates[key]
            anchor = set(amount.token_ids)
            same = [g for g in groups if g["anchor"] & anchor and producer not in g["producers"]]
            if len(same) == 1:
                group, = same
                group["anchor"].update(anchor)
            else:
                if any(g["anchor"] & anchor for g in groups):
                    continue
                ix = min(line_ids.get(i, 10**6) for i in name.token_ids)
                group = {"anchor": anchor, "producers": set(), "values": defaultdict(list), "position": ix}
                groups.append(group)
            group["producers"].add(producer)
            for key, item in candidates.items():
                group["values"][key].append(item)
    return sorted(groups, key=lambda g: (g["position"], sorted(g["anchor"])))


def _enrich_group(group, retailer, tokens, by_id, resources, *, use_resources, use_prices):
    from dataclasses import replace

    values = group["values"]
    descs = list(values["description"])
    code = set()
    for candidate in descs + values["line_total"]:
        for token_id in candidate.token_ids:
            line = by_id.get(token_id)
            if line:
                code.update(CODE.findall(line.text))
    lexical = resources["vocabulary"].get(retailer, {}) if retailer and use_resources else {}
    codebook = resources["codes"].get(retailer, {}) if retailer and use_resources else {}
    code_names = {codebook[key] for key in code if key in codebook}
    for item in descs:
        text = CURRENCY_TAIL.sub("", item.value).strip()
        if text != item.value and not _is_non_item(text):
            values["description"].append(replace(item, value=text, producer="literal-span",
                                                 specificity=max(item.specificity, 0.82)))
        candidate_text = normalized(text)
        name_options = code_names if len(code_names) == 1 else ()
        # A unique training GTIN is necessary to hypothesize a spelling correction.
        for name in name_options:
            other = normalized(name)
            if other == candidate_text or len(other) < 7 or len(other.split()) != len(candidate_text.split()):
                continue
            if PACKAGE.findall(other) != PACKAGE.findall(candidate_text) or _edit_distance(other, candidate_text) != 1:
                continue
            values["description"].append(replace(item, value=name, producer="retailer-code-one-edit",
                                                 literal=0.0, specificity=0.82, similarity=0.95,
                                                 code_match=1.0))
    for key in ITEMS:
        adjusted = []
        for item in values.get(key, ()):
            ix = min((by_id[k].index for k in item.token_ids if k in by_id), default=0)
            line = by_id.get(item.token_ids[-1])
            y = float(line.normalized_center_y) if line else 0.0
            geom = 0.0
            bounds = resources["layout_profiles"].get(retailer)
            if bounds:
                geom = float(bounds["item_y_min"] <= y <= bounds["item_y_max"])
            n = normalized(item.value)
            similarity = max(item.similarity, float(n in lexical))
            price_score, price_available = 0.0, 0.0
            if use_prices and key in ("unit_price", "line_total") and retailer:
                name = normalized(descs[0].value)
                history = resources["prices"].get(retailer, {}).get(name, ())
                observed = _valid_amount(key, item.value)
                if observed is not None and history and (key == "unit_price" or not values.get("unit_price")):
                    price_available = 1.0
                    gap = min(abs(log((float(observed) + 0.01) / (p + 0.01))) for p in history)
                    price_score = max(0.0, 1.0 - gap)
            close = any(_is_non_item(x.text.strip()) and re.match(r"(?:discount|member|promo)", x.text, re.I)
                        for x in by_id.values() if x.index in (ix, ix + 1))
            adjusted.append(replace(item, geometry=geom, similarity=similarity, discount=float(close),
                                    price=price_score, price_available=price_available))
        values[key] = adjusted
    operands = {key: [_valid_amount(key, a.value) for a in values[key]] for key in ITEMS[1:]}
    for key in ITEMS[1:]:
        changed = []
        for item in values[key]:
            own = _valid_amount(key, item.value)
            options = {**operands, key: [own]}
            consistent = any(abs(q * u - l) <= Decimal("0.02") for q in options["quantity"] for u in options["unit_price"]
                             for l in options["line_total"] if q is not None and u is not None and l is not None)
            changed.append(replace(item, arithmetic=float(consistent)))
        values[key] = changed
    return values

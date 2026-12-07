"""Receipt item reconstruction used by the evaluated Proposed Pipeline."""

import re

from . import row_repair_candidates as base
from . import row_repair_description_first, row_repair_fmh, row_repair_hero_tiptop, row_repair_price_first
from . import row_repair_description_recovery, row_repair_header_recovery, row_repair_marked_detail, row_repair_settlement


VERSION = "pantryproof-proposed-v2-retailer-row-repair-v1"
SUMMARY = re.compile(
    r"^(?:sub[ -]*total|(?:net|grand|rounded|final) total|total(?: to pay| paid)?|"
    r"amount due|balance due|total (?:item|qty|saving)s?|rounding(?: adjustment)?|"
    r"change(?: due)?|(?:sales|service) tax(?: charged| summary)?|service charge)\b",
    re.I,
)
PAYMENT = re.compile(
    r"^(?:(?:[a-z]{2,3} )?(?:visa|mastercard)(?=$|\s|[:.])|"
    r"(?:[a-z]+ )?qr (?:no\b|payment\b)|(?:mpay[ -]*)?tng\b|mpay\b|"
    r"touch[ '\u2019]*n[ '\u2019]*go\b|shop(?:ee|fe)[ -]*pay\b|"
    r"cash(?: tendered| payment)?\b|payment\b|tender\b|auth(?:orization)? code\b|"
    r"(?:lotus'?s? )?voucher\b)",
    re.I,
)
CARD_TENDER = re.compile(r"\s*(?:(?:credit|debit)\s+card|card\s+payment)\b", re.I)
FUZZY_SUMMARY = (
    "subtotal", "nettotal", "grandtotal", "roundedtotal", "finaltotal", "amountdue",
    "totalitem", "totalitems", "totalqty", "totalsaving", "totalsavings", "rounding",
    "roundingadjustment", "salestaxcharged", "servicecharge", "changedue",
)
TERMINAL = ("subtotal", "nettotal", "grandtotal", "roundedtotal", "finaltotal", "amountdue", "balancedue", "total")
NONITEM_TRAILING_WORDS = {
    "total", "sub", "subtotal", "item", "items", "qty", "quantity", "rounding",
    "saving", "savings", "adjustment", "due", "rm", "myr", "tax", "charged",
    "count", "paid", "sale", "sales", "change", "no", "payment",
}


def financial_kind(text):
    """Identify financial labels anchored at the start of a line or source span."""
    lexical = re.findall(r"[a-z]+|[0-9]+", text.casefold())
    if not lexical:
        return None
    spaced = " ".join(lexical)
    if re.match(r"^no of it(?:em|en)s{0,2} \d+ total \d", spaced):
        return "boundary"
    payment = PAYMENT.match(spaced)
    if payment:
        # A grocery description can itself begin 'cash'. Require a payment-like tail.
        tail = spaced[payment.end():].split()
        if payment.group() != "cash" or (tail and (tail[0].isdigit() or tail[0] in {"rm", "myr", "change"})):
            return "payment"
    summary = SUMMARY.match(spaced)
    if summary:
        label = summary.group().replace(" ", "")
        tail = spaced[summary.end():].split()
        if label != "total" or not tail or tail[0].isdigit() or tail[0] in NONITEM_TRAILING_WORDS:
            return "boundary" if label in TERMINAL else "summary"
    for width in range(1, min(3, len(lexical)) + 1):
        stem = "".join(lexical[:width])
        if not stem.isalpha():
            break
        # Numeric tails and other recognized summary words distinguish a damaged label from a product.
        if any(word.isalpha() and word not in NONITEM_TRAILING_WORDS for word in lexical[width:]):
            continue
        for label in FUZZY_SUMMARY:
            if abs(len(stem) - len(label)) <= 1 and base._edit_distance(stem, label) <= 1:
                return "boundary" if label in TERMINAL else "summary"
    return None


def _row_is_financial(fields, by_token):
    description = fields["description"]
    amount = fields["line_total"]
    source_lines = {by_token[token].index: by_token[token].text
                    for token in description.token_ids + amount.token_ids if token in by_token}
    return financial_kind(description.value) is not None or any(financial_kind(text) for text in source_lines.values())


def _footer_start(lines, first_item):
    for i, line in enumerate(lines):
        if line.index <= first_item or line.normalized_center_y <= 0.23:
            continue
        kind = financial_kind(line.text)
        if kind not in {"boundary", "payment"}:
            continue
        if base.ROW_AMOUNT.search(line.text):
            return line.index
        if kind == "boundary" and i + 1 < len(lines):
            next_line = lines[i + 1]
            if base.ROW_AMOUNT.fullmatch(next_line.text.strip()) or financial_kind(next_line.text) in {"summary", "boundary", "payment"}:
                return line.index
    return len(lines)


def _item_section_end(line, footer):
    return (line.index >= footer or base.SECTION_END.match(line.text.lstrip()) is not None
            or row_repair_hero_tiptop.ITEM_SECTION_END.match(line.text) is not None
            or CARD_TENDER.match(line.text) is not None
            or financial_kind(line.text) in {"boundary", "payment"})


def _add_description_first_groups(groups, lines, by_token, tokens, footer):
    # The new parser fills gaps. A token already used by a retained V2 row is
    # not available to a second purchase, even if the literal amounts agree.
    occupied = {token for group in groups for values in group["values"].values()
                for value in values for token in value.token_ids}
    claimed_details = set()

    for position, fields in row_repair_description_first.iter_rows(
        lines, tokens, at_section_end=lambda line: _item_section_end(line, footer),
    ):
        detail_tokens = {token for key, field in fields.items() if key != "description" for token in field.token_ids}
        description_tokens = set(fields["description"].token_ids)
        if (occupied & (description_tokens | detail_tokens) or claimed_details & detail_tokens
                or _row_is_financial(fields, by_token)):
            continue
        anchor = set(fields["line_total"].token_ids)
        if any(by_token[token].index >= footer for token in anchor):
            continue
        groups.append({"anchor": anchor, "values": {key: [value] for key, value in fields.items()},
                       "position": position})
        claimed_details.update(detail_tokens)


def _apply_price_first_runs(groups, lines, by_token, tokens, footer):
    for run in row_repair_price_first.iter_runs(
        lines, tokens, at_section_end=lambda line: _item_section_end(line, footer),
    ):
        paid = {token for row in run for token in row.anchor}
        names = {token for row in run for token in row.name_line.token_ids}
        if len(paid) != sum(len(row.anchor) for row in run) or any(
            _row_is_financial(row.fields, by_token) for row in run
        ):
            continue
        run_tokens = names | {token for row in run for token in row.numeric_line.token_ids}
        retained = []
        already_bound = {}
        for group in groups:
            descriptions = group["values"]["description"]
            description_tokens = {token for value in descriptions for token in value.token_ids}
            if not (group["anchor"] & paid or description_tokens & names):
                retained.append(group)
                continue
            group_tokens = {token for values in group["values"].values() for value in values
                            for token in value.token_ids}
            if (not group["anchor"] <= paid or not description_tokens <= names or not group_tokens <= run_tokens
                    or any(value.producer == "description-first-barcode" for value in descriptions)):
                # The run shares evidence with a separately supported layout.
                # Keep the prior result for the whole run.
                break
            already_bound[frozenset(group["anchor"]), frozenset(description_tokens)] = group
        else:
            for row in run:
                key = frozenset(row.anchor), frozenset(row.name_line.token_ids)
                old = already_bound.get(key)
                if old is not None and old["values"].keys() == row.fields.keys() and all(
                    value.value == row.fields[role].value
                    and set(value.token_ids) <= set(row.fields[role].token_ids)
                    for role, values in old["values"].items() for value in values
                ):
                    retained.append(old)
                else:
                    retained.append({"anchor": set(row.anchor), "position": row.name_line.index,
                                     "values": {role: [value] for role, value in row.fields.items()}})
            groups = retained
    return groups


def _apply_bound_details(groups, rows, by_token, tokens, footer):
    for row in rows:
        fields = row.fields
        anchor = set(fields["line_total"].token_ids)
        name = set(fields["description"].token_ids)
        observed = name | {token for field in fields.values() for token in field.token_ids}
        if (not anchor or not observed <= tokens.keys() or not observed <= by_token.keys()
                or any(by_token[token].index >= footer for token in observed)
                or _row_is_financial(fields, by_token)):
            continue
        matching = [i for i, group in enumerate(groups) if group["anchor"] & anchor]
        if len(matching) > 1:
            continue
        existing = matching[0] if matching else None
        claimed = observed | row.detail_tokens
        if any(claimed.intersection(value.token_ids) for i, group in enumerate(groups) if i != existing
               for values in group["values"].values() for value in values):
            continue
        if existing is None:
            if not row.fill_only:
                groups.append({"anchor": anchor, "position": row.position,
                               "values": {role: [field] for role, field in fields.items()}})
            continue

        group = groups[existing]
        descriptions = group["values"]["description"]
        if group["anchor"] != anchor or any(
            value.producer in {"description-first-barcode", "price-before-description"} for value in descriptions
        ):
            continue
        if all(name.intersection(value.token_ids) for value in descriptions):
            conflict = any(
                base._valid_amount(role, value.value) != base._valid_amount(role, field.value)
                for role, field in fields.items() if role != "description" for value in group["values"].get(role, ())
            )
            if not conflict:
                for role, field in fields.items():
                    if not group["values"].get(role):
                        group["values"][role] = [field]
        elif not row.fill_only and all(set(value.token_ids) <= row.detail_tokens for value in descriptions):
            # The old row described its own operands. Require all old source
            # evidence to belong to that detail before replacing the row.
            if all(set(value.token_ids) <= row.detail_tokens
                   for values in group["values"].values() for value in values):
                groups[existing] = {"anchor": anchor, "position": row.position,
                                    "values": {role: [field] for role, field in fields.items()}}


def _stage_groups(family, lines, by_token, tokens, source_maps, *, reconstruct, recover_description_first=True,
                  recover_price_before_description=False, recover_marked_details=False,
                  recover_fmh_details=False):
    line_ids = {token: line.index for token, line in by_token.items()}
    generic = base._row_groups(source_maps, tokens, line_ids, lines, reconstruct=reconstruct)
    groups = []
    for group in generic:
        # The old group may already combine two producers. Remove only the spans
        # with financial evidence and keep the source positions of any valid producer.
        candidates = group["values"]
        descriptions = []
        for description in candidates["description"]:
            amount = next((value for value in candidates["line_total"] if value.producer == description.producer), None)
            if amount and not _row_is_financial({"description": description, "line_total": amount}, by_token):
                descriptions.append(description)
        if descriptions:
            producers = {candidate.producer for candidate in descriptions}
            filtered = {field: [candidate for candidate in values if candidate.producer in producers]
                        for field, values in candidates.items()}
            groups.append({**group, "values": filtered,
                           "anchor": {token for candidate in filtered["line_total"] for token in candidate.token_ids},
                           "position": min(line_ids.get(token, len(lines)) for c in descriptions for token in c.token_ids)})

    repaired = []
    if reconstruct:
        for parser in (row_repair_hero_tiptop, row_repair_fmh):
            for _, fields in parser.iter_rows(family, lines, tokens):
                if _row_is_financial(fields, by_token):
                    continue
                anchor = set(fields["line_total"].token_ids)
                if not anchor or any(row["anchor"] & anchor for row in repaired):
                    continue
                repaired.append({"anchor": anchor, "values": {key: [value] for key, value in fields.items()},
                                 "position": min(line_ids[token] for token in fields["description"].token_ids)})

    anchors = {token for group in repaired for token in group["anchor"]}
    groups = repaired + [group for group in groups if not group["anchor"] & anchors]
    footer = _footer_start(lines, min(row["position"] for row in groups)) if groups else len(lines)
    groups = [group for group in groups if max(line_ids.get(token, len(lines)) for token in group["anchor"]) < footer]
    if reconstruct and recover_description_first:
        _add_description_first_groups(groups, lines, by_token, tokens, footer)
    if reconstruct and recover_price_before_description:
        groups = _apply_price_first_runs(groups, lines, by_token, tokens, footer)
    if reconstruct and recover_marked_details:
        _apply_bound_details(groups, row_repair_marked_detail.iter_rows(
            lines, tokens, at_section_end=lambda line: _item_section_end(line, footer),
        ), by_token, tokens, footer)
    if reconstruct and recover_fmh_details:
        _apply_bound_details(groups, row_repair_fmh.iter_recovered_rows(
            family, lines, tokens, at_section_end=lambda line: _item_section_end(line, footer),
        ), by_token, tokens, footer)
    return sorted(groups, key=lambda group: (group["position"], sorted(group["anchor"])))


def one_receipt(source, source_maps, resources, *, use_resources=True, reconstruct=True, use_prices=True,
                recover_description_first=True, recover_price_before_description=False,
                recover_marked_details=False, recover_fmh_details=False, refine_settlement_boundaries=False,
                recover_description_spans=False, recover_header_candidates=False):
    # Keep the accepted header generation and resource features. Replace only item grouping.
    tokens = {token.token_id: token for token in source.tokens}
    lines = base._reading_order_lines(source.tokens)
    by_token = {token: line for line in lines for token in line.token_ids}
    stores = base._pick_store(source, source_maps, lines, tokens, resources, use_resources=use_resources)
    family = next((base.normalized(c.value) for c in sorted(stores, key=lambda c: -c.specificity)
                   if c.producer == "retailer-header"), "")
    if not family:
        family = next((base.normalized(c.value) for c in stores if base.normalized(c.value) in resources["vocabulary"]), "")
    if not use_resources:
        family = ""
    headers = {
        "store_name": stores,
        "purchase_date": base._dates(source, family or None, lines, tokens, source_maps),
        "receipt_total": base._totals(source_maps, lines, tokens),
    }
    if recover_header_candidates:
        if use_resources and (store := row_repair_header_recovery.recover_store(lines, tokens, resources, stores)):
            stores.append(store)
        if not headers["purchase_date"] and (purchase_date := row_repair_header_recovery.recover_date(
            source, family, lines, tokens,
        )):
            headers["purchase_date"].append(purchase_date)
        if not headers["receipt_total"] and (total := row_repair_header_recovery.recover_total(lines, tokens)):
            headers["receipt_total"].append(total)
    # Retailer selection for rows can use the observed store prefix even when the
    # normal store scorer considers a competing header (e.g. an invoice title).
    header_hint = base.compact(f"{family} " + " ".join(line.text for line in lines[:8]))
    row_family = next((name for name in ("myhero", "tiptop") if name in header_hint), family)
    rows = _stage_groups(row_family, lines, by_token, tokens, source_maps, reconstruct=reconstruct,
                         recover_description_first=recover_description_first,
                         recover_price_before_description=recover_price_before_description,
                         recover_marked_details=recover_marked_details, recover_fmh_details=recover_fmh_details)
    if refine_settlement_boundaries:
        rows = row_repair_settlement.exclude_closed_footer_groups(rows, lines, by_token)
    if recover_description_spans:
        vocabulary = resources["vocabulary"].get(family, ()) if use_resources else ()
        row_repair_description_recovery.recover(rows, family, lines, tokens, by_token, vocabulary)
    return headers, [base._enrich_group(group, family, tokens, by_token, resources,
                                        use_resources=use_resources, use_prices=use_prices) for group in rows], family

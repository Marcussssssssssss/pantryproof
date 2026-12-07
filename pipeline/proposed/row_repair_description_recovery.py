"""Recover item name spans with explicit identifier or continuation evidence."""

from collections import Counter
from dataclasses import replace
import re

from . import row_repair_candidates as base
from .row_repair_description_first import _barcode_is_supported
from .row_repair_support import _same_item_block


_GTIN = re.compile(r"(?P<code>[0-9]{12,13}[A-Z](?=\s|[-:])|[0-9]{13,14})(?:\s*[-:]\s*|\s*)(?P<name>[A-Z].*)", re.I)
_LABELED = re.compile(r"(?:SKU|ITEM\s+CODE|PLU)\s*[:#]\s*[A-Z0-9-]{3,18}\s+(?P<name>.+)", re.I)
_REGISTER_CODE = re.compile(r"(?:(?P<category>[A-Z])\s+)?[0-9]{3,5}\s+(?P<name>[A-Z].*)", re.I)
_RECEIPT_REGISTER = re.compile(r"^INVOICE\s+NO\s*[:#]\s*\d{6,}/\d{2,}/[A-Z]\d+", re.I)
_CURRENCY = re.compile(r"\s+(?:RM|MYR)$", re.I)


def _item_text(line):
    amounts = tuple(base.ROW_AMOUNT.finditer(line.text))
    if not amounts or not base.END_ROW_AMOUNT.fullmatch(line.text[amounts[-1].end():]):
        return line.text, None
    return _CURRENCY.sub("", line.text[:amounts[-1].start()].rstrip()), amounts[-1]["amount"]


def _matched_gtin(match, amount, line, lines):
    code = match["code"]
    if code.isascii() and code.isdecimal() and _barcode_is_supported(code):
        return True
    if amount is None:
        return False
    for other in lines[max(0, line.index - 2):line.index + 3]:
        if other.index == line.index or other.ambiguous_cluster or other.overlapping_order:
            continue
        text, other_paid = _item_text(other)
        witness = _GTIN.fullmatch(text)
        if (witness and other_paid is not None
                and base._valid_amount("line_total", other_paid) == base._valid_amount("line_total", amount)
                and witness["code"].isascii() and witness["code"].isdecimal() and _barcode_is_supported(witness["code"])
                and len(witness["code"]) == len(code)
                and sum(a != b for a, b in zip(witness["code"], code)) == 1
                and base.normalized(witness["name"]) == base.normalized(match["name"])
                and any(c.isalpha() for c in match["name"])):
            return True
    return False


def _name_span(line, lines, family, vocabulary):
    text, amount = _item_text(line)
    if (explicit := _LABELED.fullmatch(text)) is not None:
        return text, explicit.span("name")
    if (code := _GTIN.fullmatch(text)) is not None and _matched_gtin(code, amount, line, lines):
        return text, code.span("name")
    if (not base.compact(family).startswith("99speedmart") or amount is None
            or not re.search(r"\b(?:RM|MYR)\b", line.text, re.I)
            or not any(_RECEIPT_REGISTER.match(row.text) for row in lines[:7])):
        return None
    code = _REGISTER_CODE.fullmatch(text)
    if code and (code["category"] or (base.normalized(code["name"]) in vocabulary
                                     and base.normalized(text) not in vocabulary)):
        if len(re.findall(r"[A-Z]{2,}", code["name"], re.I)) >= 2:
            return text, code.span("name")
    return None


def recover(groups, family, lines, tokens, by_token, vocabulary):
    """Update only descriptions with literal span evidence inside the same row."""
    name_owners = Counter(tid for row in groups for tid in {
        tid for field in row["values"]["description"] for tid in field.token_ids
    })
    for group in groups:
        owned = set(group["anchor"])
        fields = group["values"]["description"]
        for index, field in enumerate(fields):
            sources = {by_token[tid].index for tid in field.token_ids if tid in by_token}
            if len(sources) != 1:
                continue
            line = lines[next(iter(sources))]
            if line.ambiguous_cluster or line.overlapping_order:
                continue
            full, _ = _item_text(line)
            if base.normalized(_CURRENCY.sub("", field.value)) != base.normalized(full):
                continue
            span = _name_span(line, lines, family, vocabulary)
            if span:
                text, (start, end) = span
                value = text[start:end]
                refs = line.refs_for_span(start, end)
                producer = "description-code-span"
            elif line.index + 1 < len(lines) and full.count("(") > full.count(")"):
                next_line = lines[line.index + 1]
                if (not base._is_description(next_line) or next_line.text.count(")") <= next_line.text.count("(")
                        or not _same_item_block(line, next_line)
                        or any(name_owners[tid] for tid in next_line.token_ids)
                        or not any(by_token[tid].index == next_line.index + 1 for tid in owned if tid in by_token)):
                    continue
                value = f"{full} {next_line.text}"
                refs = tuple(sorted(set(field.token_ids + next_line.token_ids)))
                producer = "description-continuation-span"
            else:
                continue
            if refs and set(refs) <= tokens.keys():
                fields[index] = replace(field, value=value, token_ids=refs, producer=producer,
                                        confidence=base._confidence(refs, tokens))
                if producer == "description-continuation-span":
                    name_owners.update(next_line.token_ids)

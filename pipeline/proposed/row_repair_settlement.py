"""Corroborated payable, tender and transaction-close evidence."""

from dataclasses import dataclass
from decimal import Decimal
import re

from .row_repair_marked_detail import MONEY, money
from .row_repair_support import _edit_distance


_CURRENCY = r"(?:(?:RM|MYR)\s*)?"
_AMOUNT = rf"\s*(?::|=)?\s*{_CURRENCY}(?P<amount>{MONEY})\s*$"
_SIMPLE_PAYABLE = re.compile(rf"(?P<label>[A-Z]{{4,7}}|NET TOTAL|GRAND TOTAL|TOTAL DUE|AMOUNT DUE){_AMOUNT}", re.I)
_COMPOUND_PAYABLE = re.compile(rf"[A-Z]{{4,6}}\s+SAVINGS?\s+{MONEY}\s+TOTAL{_AMOUNT}", re.I)
_TENDER = re.compile(
    rf"(?P<kind>CASH(?:\s+(?:TENDERED|PAYMENT))?|(?:[A-Z]{{2,3}}\s+)?(?:VISA|MASTERCARD)"
    rf"|TNG\s*WALLET|TOUCH\s*['’]?N\s*['’]?\s*GO|(?:SHOP[EF]E\s*PAY|SHOPEEPAY)|CARD\s+PAYMENT){_AMOUNT}",
    re.I,
)
_CHANGE = re.compile(rf"CHANGE(?:\s+DUE)?{_AMOUNT}", re.I)
_AUTH = re.compile(r"^(?:AUTH(?:ORIZATION)?|APPROVAL)\s+CODE\b", re.I)
_CLOSE = re.compile(r"^(?:[A-Z]{3,7}\s+)?YOU\s+FOR\s+(?:SHOPPING|YOUR\s+PATRONAGE)\b", re.I)
_NEW_SECTION = re.compile(
    r"^(?:TAX\s+INVOICE\b|INVOICE\s*(?:NO\.?|NUMBER)\s*[:#]|"
    r"RECEIPT\s*(?:NO\.?|NUMBER)\s*[:#]|(?:DESC(?:RIPTION)?|ITEM)\s+(?:QTY|QUANTITY)\s+PRICE\b)",
    re.I,
)


@dataclass(frozen=True)
class Settlement:
    payable_index: int
    tender_index: int
    context_end: int
    amount: str
    tokens: tuple[str, ...]


def _payable(line):
    match = _COMPOUND_PAYABLE.fullmatch(line.text)
    if match:
        return match
    match = _SIMPLE_PAYABLE.fullmatch(line.text)
    if match:
        label = match["label"].upper()
        if label in {"TOTAL", "NET TOTAL", "GRAND TOTAL", "TOTAL DUE", "AMOUNT DUE"}:
            return match
        if len(label) == 5 and label[0] == "T" and label[-1] == "L" and _edit_distance(label, "TOTAL") == 1:
            return match
    return None


def corroborated_settlements(lines):
    """Yield printed payable amounts supported by an independent tender and close control."""
    for i, line in enumerate(lines):
        if line.ambiguous_cluster or line.overlapping_order or not (match := _payable(line)):
            continue
        amount = money(match["amount"])
        if amount <= 0:
            continue
        for j in range(i + 1, min(len(lines), i + 5)):
            terminal = lines[j]
            if _NEW_SECTION.match(terminal.text) or _payable(terminal):
                break
            tender = _TENDER.fullmatch(terminal.text)
            if tender is None or terminal.ambiguous_cluster or terminal.overlapping_order:
                continue
            controls = []
            for k in range(j + 1, min(len(lines), j + 6)):
                follower = lines[k]
                if _NEW_SECTION.match(follower.text) or _payable(follower) or _TENDER.fullmatch(follower.text):
                    break
                if not follower.ambiguous_cluster and not follower.overlapping_order:
                    controls.append((k, follower.text))
            closing = next((k for k, text in controls if _CLOSE.match(text) or _AUTH.match(text)), None)
            change = [(k, money(control["amount"])) for k, text in controls if (control := _CHANGE.fullmatch(text))]
            tender_amount = money(tender["amount"])
            if tender["kind"].upper().startswith("CASH"):
                if len(change) != 1 or tender_amount - change[0][1] != amount:
                    continue
                context_end = change[0][0]
            else:
                if tender_amount != amount or any(value != Decimal(0) for _, value in change):
                    continue
                if closing is None and not change:
                    continue
                context_end = max(k for k in (closing, *(k for k, _ in change)) if k is not None)
            refs = line.refs_for_span(*match.span("amount"))
            if refs:
                yield Settlement(i, j, context_end, match["amount"], refs)
            break


def exclude_closed_footer_groups(groups, lines, by_token):
    """Discard groups wholly inside a corroborated, closed transaction suffix."""
    if not groups:
        return groups
    first_purchase = min(row["position"] for row in groups)
    ranges = []
    for settlement in corroborated_settlements(lines):
        if settlement.payable_index <= first_purchase:
            continue
        close = None
        for line in lines[settlement.context_end:min(len(lines), settlement.tender_index + 14)]:
            if _NEW_SECTION.match(line.text):
                break
            if _CLOSE.match(line.text) and not line.ambiguous_cluster and not line.overlapping_order:
                close = line.index
                break
        if close is not None:
            end = next((line.index for line in lines[close + 1:] if _NEW_SECTION.match(line.text)), len(lines))
            ranges.append((close, end))
    return [
        row for row in groups
        if not any(
            all(token in by_token and close < by_token[token].index < end
                for token in row["anchor"] | {tid for field in row["values"]["description"] for tid in field.token_ids})
            for close, end in ranges
        )
    ]

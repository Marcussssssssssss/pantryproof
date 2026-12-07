"""Receipt-literal boundaries for the opt-in baseline corrections."""

import re


_AMOUNT = r"(?:RM\s*|MYR\s*|\$\s*)?\d+(?:,\d{3})*\.\d{2}"
_MONEY_BODY = rf"(?:[-−]?\s*{_AMOUNT}|\(\s*{_AMOUNT}\s*\))"
_TOTAL = r"(?:GRAND\s+TOTAL|NET\s+TOTAL|ROUNDED\s+TOTAL|SUB[-\s]*TOTAL|TOTAL(?:\s+SALES(?:\s+INCLUSIVE\s+SALES\s+TAX)?)?)"
_PAYMENT = r"(?:AMOUNT\s+PAID|PAYMENT(?:\s+TOTAL)?|TOTAL\s+PAID|CASH(?:\s+CHANGE)?|CHANGE|TENDER(?:ED)?|BALANCE\s+DUE|CARD\s+PAYMENT|DEBIT\s+CARD|CREDIT\s+CARD)"
_TOTAL_OR_PAYMENT = re.compile(
    rf"\s*(?:{_TOTAL}|{_PAYMENT})(?:\s*\(\s*(?:RM|MYR)\s*\))?\s*[:=]?\s*(?:{_MONEY_BODY})?\s*",
    re.IGNORECASE,
)
_FINANCIAL_ADJUSTMENT = re.compile(
    rf"\s*(?:ROUNDING(?:\s+ADJUSTMENT)?|SERVICE\s+CHARGE|TAX|SALES\s+TAX)\s*[:=]?\s*(?:{_MONEY_BODY})?\s*",
    re.IGNORECASE,
)
_SETTLEMENT_FRAGMENT = re.compile(
    rf"\s*(?:DISC|\{{\s*{_AMOUNT}\s*\}}\s*(?:TNG|QR)|(?:[A-Z]+\s+)?QR)\s*[:=]?\s*{_MONEY_BODY}\s*",
    re.IGNORECASE,
)
_PROMOTION = re.compile(
    rf"\s*(?:DISCOUNT|PROMO(?:TION)?|MEMBER\s+DISCOUNT|VOUCHER)(?:\s*[:=@-]?\s*"
    rf"(?:{_MONEY_BODY}|\d+)){{0,2}}\s*[@:]?\s*",
    re.IGNORECASE,
)
_IDENTIFIER = re.compile(
    r"^\s*(?:(?P<explicit>BARCODE|ITEM\s+CODE|SKU|PLU)\b\s*[:=#]?\s*(?P<labelled>[A-Z]*\d[A-Z0-9-]*)"
    r"|(?P<gtin>\d{14}|\d{13}|\d{12}|\d{8}))(?:\s+|(?=$))",
    re.IGNORECASE | re.ASCII,
)
_BARCODE_OPERANDS = re.compile(r"\s*\d+(?:\.\d+)?\s*[x×]\s*(\d{8}|\d{12,14})\s*", re.IGNORECASE)
_MEASURE_ONLY = re.compile(
    r"\s*(?P<quantity>\d+(?:\.\d+)?)\s+(?:KG|G|LB|L|ML|BTL\.?|PCS?\.?|PKT\.?|UNIT|PACK)\s*",
    re.IGNORECASE,
)
_PACKAGE_ONLY = re.compile(r"\s*\d+(?:\.\d+)?\s+\d+(?:\.\d+)?(?:KG|G|LB|L|ML)\s*", re.IGNORECASE)
_DISCOUNT_COLUMN_HEADER = re.compile(
    r"\s*(?:DESCRIPTION|DESC|ITEM)\s+(?:QTY\s+)?(?:U[./]?\s*PRICE|UNIT\s+PRICE|PRICE)"
    r"\s+(?:DISC|DISCOUNT)\s+(?:AMOUNT|LINE\s+TOTAL)\s*",
    re.IGNORECASE,
)
_PRICE_TIMES_QUANTITY = re.compile(
    rf"\s*(?P<description>.+?)\s+(?P<unit_price>{_AMOUNT})\s*[*x×]\s*"
    rf"(?P<quantity>\d+(?:\.\d+)?)\s+(?P<line_total>{_AMOUNT})\s*",
    re.IGNORECASE,
)
_MONEY_LITERAL = re.compile(_AMOUNT, re.IGNORECASE)


def financial_row_indices(texts: tuple[str, ...]) -> frozenset[int]:
    """Recognize complete controls and fragments adjacent to a settlement anchor."""
    anchors = {index for index, text in enumerate(texts) if _TOTAL_OR_PAYMENT.fullmatch(text)}
    return frozenset(
        index for index, text in enumerate(texts)
        if index in anchors or _FINANCIAL_ADJUSTMENT.fullmatch(text)
        or (_SETTLEMENT_FRAGMENT.fullmatch(text) and any(index + shift in anchors for shift in (-2, -1, 1, 2)))
    )


def is_promotion_line(text: str) -> bool:
    return _PROMOTION.fullmatch(text) is not None


def _valid_gtin(text: str) -> bool:
    digits = [int(ch) for ch in reversed(text)]
    return any(digits) and sum(digit * (1 if i % 2 == 0 else 3) for i, digit in enumerate(digits)) % 10 == 0


def product_description_start(text: str) -> int:
    """Return a literal boundary after an explicit identifier or checksum-valid GTIN."""
    operands = _BARCODE_OPERANDS.fullmatch(text)
    if operands is not None and _valid_gtin(operands[1]):
        return len(text)
    match = _IDENTIFIER.match(text)
    if match is not None and (match["explicit"] or _valid_gtin(match["gtin"])):
        return match.end()
    return 0


def standalone_measure(text: str) -> re.Match[str] | None:
    """Recognize a dedicated quantity with a printed unit and no product text."""
    return _MEASURE_ONLY.fullmatch(text)


def is_package_only(text: str) -> bool:
    return _PACKAGE_ONLY.fullmatch(text) is not None


def has_discount_column_header(text: str) -> bool:
    return _DISCOUNT_COLUMN_HEADER.fullmatch(text) is not None


def price_times_quantity(text: str) -> re.Match[str] | None:
    """Recognize explicit unit-price × quantity and paid amount on a seeded row."""
    match = _PRICE_TIMES_QUANTITY.fullmatch(text)
    if (match is None or not any(ch.isalpha() for ch in match["description"])
            or _MONEY_LITERAL.fullmatch(match["quantity"])):
        return None
    return match

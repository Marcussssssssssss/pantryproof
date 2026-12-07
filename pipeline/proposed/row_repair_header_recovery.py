"""Bounded header candidate recovery from transaction and retailer evidence."""

from datetime import date
import re

from . import row_repair_candidates as base
from . import row_repair_dates
from .row_repair_settlement import corroborated_settlements, money


_LEGAL = re.compile(r"\s+(?P<suffix>[^\W\d_]{3})\.?\s+BHD\.?$", re.I)
_REGISTRATION = re.compile(r"\s+\((?P<registration>\d{5,10}-[A-Z0-9])\)$", re.I)
_INVOICE = re.compile(r"^(?P<label>[A-Z]{5,8})\s+NO\.?\s*:\s*(?P<identifier>[A-Z0-9-]{8,35})\s+(?P<date>\d{1,2}/\d{1,2}/(?:\d{2}|\d{4}))$", re.I)
_CASHIER = re.compile(r"^(?P<label>[A-Z]{5,9})(?:\s*:\s*|\s+).+\s+(?:[01]?\d|2[0-3]):[0-5]\d:[0-5]\d$", re.I)
_REGISTER_INVOICE = re.compile(
    r"^INV(?:OICE)?\s*NO\s*:\s*(?P<date>(?:19|20)\d{6})/(?P<store>\d{3,5})/(?P<register>\d{2,4})/(?P<sequence>\d{3,6})$",
    re.I,
)
_REGISTER_FOOTER = re.compile(r"^ST\s*:\s*(?P<store>\d{3,5})\s+NO\s*:\s*(?P<register>\d{2,4})\b.*\b\d{1,2}:(?P<sequence>\d{3,6})$", re.I)
_STORE_STOP = {"market", "hypermarket", "supermarket", "retail", "trading", "holdings", "limited", "group"}


def _clear(line):
    return not line.ambiguous_cluster and not line.overlapping_order


def _candidate(value, refs, tokens, label, specificity, *, literal=1.0):
    if refs and set(refs) <= tokens.keys():
        return base.Candidate(value, refs, label, base._confidence(refs, tokens), specificity, literal=literal)
    return None


def recover_store(lines, tokens, resources, existing):
    """Offer a frozen retailer name only with a supported second check."""
    names = resources["store_names"]
    aliases = resources["store_aliases"]
    already = {base.normalized(field.value) for field in existing}
    candidates = {}
    for line in lines[:4]:
        if not _clear(line):
            continue
        registration = _REGISTRATION.search(line.text)
        name_text = line.text[:registration.start()] if registration else line.text
        suffix = _LEGAL.search(name_text)
        if suffix is None:
            continue
        key = base.compact(name_text)
        if len(key) < 14:
            continue
        for canonical_key, name in names.items():
            if base.normalized(name) in already or base._edit_distance(key, canonical_key) != 1:
                continue
            if registration:
                supported = aliases.get(canonical_key + base.compact(registration["registration"])) == name
            elif canonical_key.endswith("sdnbhd") and base.compact(name_text[:suffix.start()]) == canonical_key[:-6]:
                supported = True
            else:
                distinctive = {word for word in re.findall(r"[a-z]{4,}", name.casefold()) if word not in _STORE_STOP}
                supported = suffix["suffix"].casefold() == "sdn" and any(
                    _clear(other) and any(re.search(rf"\b{word}\s+(?:MARKET|HYPERMARKET|SUPERMARKET)\b", other.text, re.I)
                                          for word in distinctive)
                    for other in lines if other.index != line.index
                )
            if supported:
                candidates[name] = _candidate(name, line.token_ids, tokens, "corroborated-store-header", 0.95, literal=0.0)
    if len(candidates) != 1 or any(aliases.get(base.compact(option.value), option.value) in names.values()
                                   for option in existing):
        return None
    return next(iter(candidates.values()))


def _damaged_invoice_date(line, next_line):
    match = _INVOICE.fullmatch(line.text)
    if match is None or base._edit_distance(match["label"].casefold(), "invoice") > 2:
        return None
    cashier = _CASHIER.fullmatch(next_line.text)
    if (cashier is None or base._edit_distance(cashier["label"].casefold(), "cashier") > 1
            or not _clear(next_line) or not row_repair_dates._is_near(next_line, line)):
        return None
    calendar = row_repair_dates._NUMERIC.fullmatch(match["date"])
    value = row_repair_dates._calendar_value(calendar) if calendar else None
    if value and value[0].replace("-", "") in match["identifier"]:
        return value[0], match.span("date")
    return None


def _registered_invoice_date(line, lines, aeon):
    match = _REGISTER_INVOICE.fullmatch(line.text) if aeon else None
    if not match:
        return None
    terminal = [witness for later in lines[-12:] if _clear(later) and later.index > line.index
                if (witness := _REGISTER_FOOTER.fullmatch(later.text))]
    if len(terminal) != 1 or any(match[field] != terminal[0][field] for field in ("store", "register", "sequence")):
        return None
    literal = match["date"]
    try:
        value = date(int(literal[:4]), int(literal[4:6]), int(literal[6:])).isoformat()
    except ValueError:
        return None
    return value, match.span("date")


def recover_date(source, family, lines, tokens):
    """Recover one agreed purchase date from a corroborated invoice identifier."""
    aeon = base.compact(family).startswith("aeonbig") or any(
        re.match(r"^AEON\s+BIG\b", line.text, re.I) for line in lines[:3] if _clear(line)
    )
    candidates = {}
    for i, line in enumerate(lines[:8]):
        if not _clear(line):
            continue
        date_span = _damaged_invoice_date(line, lines[i + 1]) if i + 1 < len(lines) else None
        if date_span is None:
            date_span = _registered_invoice_date(line, lines, aeon)
        if date_span:
            value, span = date_span
            refs = line.refs_for_span(*span)
            previous = candidates.get(value, ())
            candidates[value] = tuple(dict.fromkeys((*previous, *refs)))
    if len(candidates) != 1:
        return None
    (value, refs), = candidates.items()
    if any(candidate.value != value for candidate in row_repair_dates.purchase_date_candidates(source, retailer_profile=family)):
        return None
    return _candidate(value, refs, tokens, "corroborated-invoice-date", 0.93)


def recover_total(lines, tokens):
    observed = tuple(corroborated_settlements(lines))
    if not observed or len({money(item.amount) for item in observed}) != 1:
        return None
    first = observed[0]
    return _candidate(first.amount, first.tokens, tokens, "corroborated-payable", 0.91)

"""Keep the production reconstruction and its original OCR evidence together."""

from dataclasses import dataclass, replace

from pipeline import layout_b2
from pipeline.contracts import FieldStatus, ReceiptFieldName, ReceiptItemRow, ReceiptOutput, StructuredField


VERSION = "pantryproof-proposed-v2-retailer-row-repair-v1"
HEADERS = {
    "store_name": ReceiptFieldName.STORE_NAME,
    "purchase_date": ReceiptFieldName.PURCHASE_DATE,
    "receipt_total": ReceiptFieldName.RECEIPT_TOTAL,
}
ITEMS = {
    "description": ReceiptFieldName.ITEM_DESCRIPTION,
    "quantity": ReceiptFieldName.QUANTITY,
    "unit_price": ReceiptFieldName.UNIT_PRICE,
    "line_total": ReceiptFieldName.LINE_TOTAL,
}
MISSING = "No supported extraction for this field."


@dataclass(frozen=True, slots=True)
class ReconstructedReceipt:
    baseline: layout_b2.B2ExtractionResult
    output: ReceiptOutput
    originals: dict[str, StructuredField]
    probabilities: dict[str, float]
    disposition: str


def _project_field(receipt_id, key, role, choice, row_id=None):
    field_id = f"{row_id or receipt_id}:reconstructed:{key}"
    if choice is None:
        return StructuredField(field_id, receipt_id, role, FieldStatus.MISSING,
                               item_row_id=row_id, unresolved_reason=MISSING)
    return StructuredField(field_id, receipt_id, role, FieldStatus.EXTRACTED,
                           value=choice.value, item_row_id=row_id, source_token_ids=choice.token_ids)


def _row_sources(fields):
    return set().union(*(set(field.source_token_ids) for field in fields))


def _match_original_row(fields, originals):
    available = tuple(originals.values())
    selected = _row_sources(fields.values())
    candidate = max(available, key=lambda item: len(selected & _row_sources(item.fields)), default=None)
    if candidate is not None and selected & _row_sources(candidate.fields):
        return originals.pop(candidate.row_id)
    return None


def reconstruct_receipt(baseline, runtime):
    original = baseline.receipt_output
    source = original.source_evidence
    extraction = runtime.extract(source, baseline=baseline)
    headers = {key: _project_field(source.receipt_id, key, role, extraction.headers[key])
               for key, role in HEADERS.items()}
    probabilities = {headers[key].field_id: choice.probability
                     for key, choice in extraction.headers.items()
                     if choice is not None and choice.probability is not None}
    originals = {field.field_id: getattr(original, key) for key, field in headers.items()}
    available_rows = {row.row_id: row for row in original.items}
    rows = []
    for position, choices in enumerate(extraction.items, 1):
        if not any(choice is not None for choice in choices.values()):
            continue
        row_id = f"{source.receipt_id}:reconstructed:{position}"
        fields = {key: _project_field(source.receipt_id, key, role, choices[key], row_id)
                  for key, role in ITEMS.items()}
        row = ReceiptItemRow(row_id, source.receipt_id, **fields)
        rows.append(row)
        previous = _match_original_row(fields, available_rows)
        if previous is not None:
            originals.update({field.field_id: getattr(previous, key) for key, field in fields.items()})
        probabilities.update({fields[key].field_id: choice.probability for key, choice in choices.items()
                              if choice is not None and choice.probability is not None})
    output = replace(original, **headers, items=tuple(rows), extractor_version=VERSION,
                     extraction_status=layout_b2._extraction_status(
                         headers["store_name"], headers["purchase_date"], tuple(rows), headers["receipt_total"]))
    return ReconstructedReceipt(baseline, output, originals, probabilities, extraction.disposition)

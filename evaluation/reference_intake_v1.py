"""Read independent annotation records into the existing Tier A schema."""

from evaluation.reference_schema import (
    AdjudicationEventReference, AnnotationEventReference, AnnotationProvenance, QADiagnosticStatus,
    ReferenceAvailability, ReferenceField, ReferenceItemRow, ReferenceQADiagnostic, ReferenceRecordStatus,
    ReferenceValue, ReferenceValueKind, TierAReferenceReceipt,
)
from evaluation.reference_validation import validate_evaluation_ready_receipt
from pipeline.contracts import ReceiptFieldName


def _field(record: dict) -> ReferenceField:
    value = record["value"]
    if value is not None:
        value = ReferenceValue(**{
            **value, "value_kind": ReferenceValueKind(value["value_kind"]),
            "derivation_evidence_field_ids": tuple(value["derivation_evidence_field_ids"]),
        })
    return ReferenceField(**{
        **record, "value": value, "field_name": ReceiptFieldName(record["field_name"]),
        "availability": ReferenceAvailability(record["availability"]),
    })


def finalized_reference(record: dict) -> TierAReferenceReceipt:
    """Decode a finalized `reference` record or fail; do not infer missing values."""
    provenance = record["provenance"]
    reference = TierAReferenceReceipt(**{
        **record, "status": ReferenceRecordStatus(record["status"]),
        "provenance": AnnotationProvenance(**{
            **provenance,
            "annotation_events": tuple(AnnotationEventReference(**e) for e in provenance["annotation_events"]),
            "adjudication_events": tuple(AdjudicationEventReference(**e) for e in provenance["adjudication_events"]),
        }),
        "store_name": _field(record["store_name"]), "purchase_date": _field(record["purchase_date"]),
        "receipt_total": _field(record["receipt_total"]),
        "items": tuple(ReferenceItemRow(**{
            **row, **{name: _field(row[name]) for name in ("description", "quantity", "unit_price", "line_total")},
        }) for row in record["items"]),
        "qa_diagnostics": tuple(ReferenceQADiagnostic(**{
            **q, "status": QADiagnosticStatus(q["status"]), "related_field_ids": tuple(q["related_field_ids"]),
        }) for q in record["qa_diagnostics"]),
    })
    validate_evaluation_ready_receipt(reference)
    return reference

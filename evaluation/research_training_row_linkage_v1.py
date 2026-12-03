"""Intake for the Master Control-approved B2 TRAINING row-linkage decision."""

from dataclasses import dataclass
from io import BytesIO
import json
from zipfile import ZipFile

from evaluation.research_alignment_v1 import PredictionOrder
from evaluation.research_files import decode, digest, pin_bytes
from evaluation.reference_schema import ReferenceAvailability


APPROVED_ZIP_SHA256 = "d6b32db6c8af1edf6696b693fb3486680105f9b2fc40194d29b65cfa7c136282"
APPROVAL_REFERENCE = "MC-RESEARCH03-FIT-ROW-LINKAGE-ADJUDICATION-APPROVAL-20261203-01"
_ADJUDICATION_MEMBER = "fit_stage_b2_row_linkage.json"
_RELEASE_MEMBER = "source/adopted_training_reference_release.json"


@dataclass(frozen=True)
class AdjudicatedGoldDescription:
    row_id: str
    source_order: int
    field_id: str
    original_availability: ReferenceAvailability
    adopted_availability: ReferenceAvailability
    adopted_adjudication_event_id: str | None


@dataclass(frozen=True)
class TrainingRowLinkageCase:
    case_id: str
    prediction_order: PredictionOrder
    pairs: tuple[tuple[str, str], ...]
    prediction_only: tuple[str, ...]
    reference_only: tuple[str, ...]
    gold_descriptions: tuple[AdjudicatedGoldDescription, ...]
    ocr_sha256: str


@dataclass(frozen=True)
class TrainingRowLinkageAdjudication:
    approval_reference: str
    source_sha256: str
    adjudication_sha256: str
    training_release_sha256: str
    study_sha256: str
    matcher_sha256: str
    bundle_id: str
    prediction_sha256: str
    references_sha256: str
    join_sha256: str
    orders_sha256: str
    fitting_complement_sha256: str
    cases: tuple[TrainingRowLinkageCase, ...]


def _case(record):
    order = decode(PredictionOrder, record["verified_prediction_order"])
    receipt_id = record["receipt_id"]
    prediction_only = tuple(record["prediction_only"])
    reference_only = tuple(record["reference_only"])
    gold = record["gold_rows"]
    predicted = record["prediction_rows"]
    if (record["system_id"] != "B2" or record["fitting_eligible"] is not True
            or record["bundle_id"] != order.bundle_id or receipt_id != order.receipt_id
            or record["pairs"] or record["unresolved"]
            or prediction_only != order.row_ids
            or prediction_only != tuple(row["prediction_row_id"] for row in predicted)
            or reference_only != tuple(row["gold_row_id"] for row in gold)
            or any(row["disposition"] != "PREDICTION_ONLY" for row in predicted)
            or any(row["disposition"] != "REFERENCE_ONLY" for row in gold)):
        raise ValueError("The approved case must account for every row without a pair or unresolved row.")

    descriptions = tuple(AdjudicatedGoldDescription(
        row["gold_row_id"], row["source_order"], row["description_field_id"],
        ReferenceAvailability(row["original_description_availability"]),
        ReferenceAvailability(row["adopted_description_availability"]),
        row["adopted_description_adjudication_event_id"],
    ) for row in gold)
    unavailable = tuple(row.row_id for row in descriptions
                        if row.adopted_availability is ReferenceAvailability.UNAVAILABLE)
    if (unavailable != tuple(record["unavailable_gold_description_row_ids"])
            or any(row.original_availability is not ReferenceAvailability.UNAVAILABLE
                   for row in descriptions if row.row_id in unavailable)):
        raise ValueError("The approved unavailable descriptions must preserve their original state.")

    return TrainingRowLinkageCase(
        receipt_id.rsplit("-", 1)[-1], order, (), prediction_only, reference_only,
        descriptions, record["source_evidence"]["ocr_source_sha256"],
    )


def read_training_row_linkage(pin, *, study_sha256, rules_sha256, bindings_sha256, order_witness_sha256):
    """Read only the approved ZIP and bind its TRAINING release to the active request."""
    if type(pin) is not dict or pin.get("sha256") != APPROVED_ZIP_SHA256:
        raise ValueError("Use the exact Master Control-approved B2 TRAINING row-linkage ZIP.")
    with ZipFile(BytesIO(pin_bytes(pin))) as archive:
        adjudication_bytes = archive.read(_ADJUDICATION_MEMBER)
        release_bytes = archive.read(_RELEASE_MEMBER)

    record = json.loads(adjudication_bytes)
    release = json.loads(release_bytes)
    pins = record["pins"]
    b2 = record["b2_binding"]
    if (record["schema"] != "research03-fit-stage-b2-row-linkage-v1"
            or record["partition"] != "TRAINING" or record["fit_stage_label_input_baseline"] != "B2"
            or record["official_matcher_threshold_preserved"] != "3/5"
            or record["matcher_output_used_for_adjudication"] is not False
            or (record["fitting_complement_receipts"], record["fitting_exclusions"], b2["verified_receipts"])
                != (69, 17, 86)
            or release["schema"] != "pantryproof-baseline-reference-release-v1"
            or release["held_out_freeze_sha256"] is not None
            or (release["study_sha256"], release["comparison_rules_sha256"],
                release["bindings_sha256"], release["order_witness_sha256"]) != (
                    study_sha256, rules_sha256, bindings_sha256, order_witness_sha256)
            or (pins["adopted_study"]["sha256"], pins["adopted_training_release"]["sha256"],
                pins["predictions"]["sha256"], pins["compatible_gold"]["sha256"]) != (
                    study_sha256, digest(release_bytes), release["prediction_sha256"], release["references_sha256"])):
        raise ValueError("The row-linkage ZIP must bind the active study and adopted TRAINING release.")

    return TrainingRowLinkageAdjudication(
        APPROVAL_REFERENCE, APPROVED_ZIP_SHA256, digest(adjudication_bytes), digest(release_bytes),
        study_sha256, release["matcher_sha256"], b2["bundle_id"], release["prediction_sha256"],
        release["references_sha256"], b2["join_semantic_sha256"], b2["orders_semantic_sha256"],
        record["fitting_complement_semantic_sha256"], tuple(_case(row) for row in record["receipts"]),
    )

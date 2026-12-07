"""Check portable inference against the earlier frozen validation predictions."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import platform
import sys
import unicodedata


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pipeline.contracts import (
    OcrSourceToken,
    Point,
    ReceiptSourceEvidence,
    SourceEvidenceDecision,
    SourceEvidenceGateResult,
    SourceProcessingStatus,
    SourceProvenance,
)
from pipeline.layout_b2 import extract_b2
from pipeline.proposed.row_repair_runtime import RowRepairRuntime


OCR_SHA256 = "fc486690fc8a570fcc53b452ac1ad39b7f0b680beac818b9875ba8bba8c1447c"
PREDICTIONS_SHA256 = "c6e898fcbaf9760c1d03126e73f880509e8e05c72308e41520831340c48b0239"


def read_validation_file(path: Path, expected: str) -> dict:
    sealed = {"heldout", "heldouttest", "testannotation"}
    names = {part.casefold().replace("-", "").replace("_", "") for part in path.resolve().parts}
    if names & sealed:
        raise ValueError("The parity check only accepts the released validation evidence.")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"Unexpected validation evidence: {path.name}.")
    return json.loads(raw)


def source_evidence(record: dict) -> ReceiptSourceEvidence:
    tokens = tuple(OcrSourceToken(**{
        **token, "polygon": tuple(Point(**point) for point in token["polygon"]),
    }) for token in record["tokens"])
    gate = SourceEvidenceGateResult(**{
        **record["gate_result"],
        "decision": SourceEvidenceDecision(record["gate_result"]["decision"]),
        "reasons": tuple(record["gate_result"]["reasons"]),
    })
    return ReceiptSourceEvidence(
        receipt_id=record["receipt_id"],
        image_id=record["image_id"],
        provenance=SourceProvenance(**record["provenance"]),
        processing_status=SourceProcessingStatus(record["processing_status"]),
        tokens=tokens,
        gate_result=gate,
    )


def verify_fields(observed, expected) -> tuple[int, list[dict]]:
    def values(fields):
        return {key: field.value if field is not None else None for key, field in fields.items()}

    expected_headers = {role: expected[role] for role in observed.headers}
    if (values(observed.headers) != expected_headers
            or [values(row) for row in observed.items] != expected["items"]
            or observed.execution_state != expected["execution_state"]
            or observed.disposition != expected["disposition"]
            or observed.store_profile != expected.get("retailer_profile", "")):
        raise ValueError("Prepared receipt values, metadata, or decision differ.")
    checked = 0
    differences = []
    ledger = expected.get("verification", [])
    if observed.execution_state == "STRUCTURED_OUTPUT" and len(ledger) != 3 + 4 * len(observed.items):
        raise ValueError("The earlier field evidence does not cover the receipt.")
    for field in ledger:
        ordinal = field["row_ordinal"]
        group = observed.headers if ordinal is None else observed.items[ordinal]
        choice = group[field["field"]]
        if choice is not None:
            evidence = (choice.token_ids, choice.producer, choice.probability, choice.alternatives, choice.eligible)
            checked += 1
        else:
            evidence = ((), None, None, 0, False)
        expected_evidence = (
            tuple(field["ocr_token_ids"]), field["producer"], field["probability"],
            field["alternatives"], field["status"] == "AUTO_ACCEPT",
        )
        if evidence[:2] != expected_evidence[:2] or evidence[4] != expected_evidence[4]:
            raise ValueError(f"Source selection or review eligibility differs for {field['field']}.")
        if evidence[2:4] != expected_evidence[2:4]:
            differences.append({
                "field": field["field"], "row_ordinal": ordinal,
                "archived_probability": expected_evidence[2], "current_probability": evidence[2],
                "archived_candidate_count": expected_evidence[3], "current_candidate_count": evidence[3],
            })
    return checked, differences


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ocr", type=Path, required=True, help="Frozen common VALIDATION OCR input.")
    parser.add_argument("--predictions", type=Path, required=True, help="Frozen row-reconstruction VALIDATION predictions.")
    parser.add_argument("--runtime-assets", type=Path, default=ROOT / "artifacts/row-repair-runtime",
                        help="Directory containing the provisioned fitted profile and retailer resources.")
    args = parser.parse_args()

    ocr = read_validation_file(args.ocr, OCR_SHA256)
    predictions = read_validation_file(args.predictions, PREDICTIONS_SHA256)
    expected = {record["receipt_id"]: record for record in predictions["records"]}
    if predictions["partition"] != "VALIDATION" or len(ocr) != 29 or set(ocr) != set(expected):
        raise ValueError("The comparison cohort differs from the released validation cohort.")
    assets = args.runtime_assets
    runtime = RowRepairRuntime.from_files(assets / "row_repair_model.json", assets / "retailer_resources.json")
    decisions = Counter()
    checked = 0
    differences = []
    recovered = []
    for receipt_id, record in sorted(ocr.items()):
        prior = expected[receipt_id]
        if prior["ocr_sha256"] != record["approved_sha256"]:
            raise ValueError("The prediction does not bind to the supplied OCR record.")
        source = source_evidence(record["source"])
        if source.processing_status is SourceProcessingStatus.OCR_COMPLETED:
            try:
                extract_b2(source)
            except ValueError as error:
                if error.args != ("An item row requires extracted OCR-backed field evidence.",):
                    raise
                recovered.append(receipt_id)
        # The pinned predictions belong to the V2 control.
        observed = runtime.extract(source, recover_description_first=False, recover_price_before_description=False)
        try:
            selected, moved = verify_fields(observed, prior)
        except ValueError as error:
            raise ValueError(f"Parity failed on validation receipt {receipt_id}.") from error
        checked += selected
        differences.extend({"receipt_id": receipt_id, **item} for item in moved)
        decisions[observed.disposition] += 1
    if (len(recovered) != 1 or len(differences) != 2
            or {item["receipt_id"] for item in differences} != set(recovered)
            or {item["field"] for item in differences} != {"store_name", "receipt_total"}):
        raise ValueError("Confidence differences must be isolated to the two extra donor headers on the B2 recovery receipt.")
    print(json.dumps({
        "python": platform.python_version(),
        "unicode_data": unicodedata.unidata_version,
        "validation_receipts": len(ocr),
        "exact_value_and_source_receipts": sum(decisions.values()),
        "exact_calibrated_selected_fields": checked - len(differences),
        "selected_fields": checked,
        "donor_recovery_confidence_differences": differences,
        "decisions": decisions,
        "ocr_sha256": OCR_SHA256,
        "comparison_prediction_sha256": PREDICTIONS_SHA256,
    }, sort_keys=True))


if __name__ == "__main__":
    main()

"""Compare the audited Receipt A archive with a pinned independent reference."""
import argparse
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path
import sys

from evaluation.prediction_adapters import _adapt_structured_output
from evaluation.prediction_schema import PredictionProvenance
from evaluation.reference_intake_v1 import finalized_reference
from evaluation.reference_schema import ReferenceAvailability
from evaluation.research_alignment_v1 import PredictionOrder, _check_threshold
from evaluation.research_comparison_v1 import ComparisonRules, align_prediction_fields, field_correct, reference_value
from evaluation.research_files import decode, digest, read_json, write_artifact
from evaluation.research_metrics_v0 import AlignedField, Match, _field_counts
from evaluation.research_runner_v0 import canonical_bytes
from evaluation.research_runtime import unicode_matcher
from pipeline.contracts import ReceiptOutput
from scripts.receipt_a_evaluation import UNICODE_PYTHON


SESSION = Path(r"C:\Users\Marcus\AppData\Local\PantryProofPrototypeSession\receipt-a-1795940509")
RECEIPT_ID = "phys-53d4fd7f0128-c014"
ORIGINAL_SHA = "c40dd5b6e4eac70ce723615e13a3cae2d42de4d8f4a22cd4b76422a2012dcd43"
ARCHIVE_SHA = {
    "session.json": "b11bf5abfdef5f09bc57cb8d6cf5a6dddc41cbf9cfd07da5bef3a466946613ec",
    "outcome.json": "a925bbaa2f06153d2156bb9aaf118d5a97e6183e52c2c859525d1bacc71cb809",
    "ocr.json": "069de18e159fd3f2ca709a75247a7b4d4b6f0c21ab3abb1e0ab04d4baac5cf20",
    "methods.json": "d7cef09cf5b86e453fbea518aa9862b590d765567695172c59dc6a2bfe170d74",
    "evaluation.json": "9b949efef732a192d8051826717b0613d772b21fedc3f6514876f9d1dfa9c763",
    "receipt-review-v1.json": "5eb1462dc865ba9ffdebf8c21a17974b4c4b1ac49584d937adaee54b26ce72a0",
}
BASELINES = ("B1", "B2", "B3")
OUTPUT_NAME = "evaluation-only.json"


def read_private(path, sha):
    if path.resolve() != path:
        raise ValueError("Private artifact path redirected.")
    return read_json({"path": path, "sha256": sha})


def read_saved():
    saved = {name: read_private(SESSION / name, sha) for name, sha in ARCHIVE_SHA.items()}
    session, outcome, ocr, methods = (saved[name] for name in ("session.json", "outcome.json", "ocr.json", "methods.json"))
    source = ocr["source"]
    source_sha = digest(canonical_bytes(source))
    if (session["scope"] != "RECEIPT_A_CONVENTIONAL_DEVELOPMENT_ONLY" or session["formal_research"] is not False
            or session["receipt_id"] != RECEIPT_ID or outcome["receipt_id"] != RECEIPT_ID
            or any(record["original_sha256"] != ORIGINAL_SHA for record in (session, outcome, ocr))
            or outcome["session_sha256"] != ARCHIVE_SHA["session.json"]
            or outcome["review_sha256"] != ARCHIVE_SHA["receipt-review-v1.json"]
            or outcome["status"] != "OCR_COMPLETED" or ocr["source_binding"] is not True
            or ocr["source_sha256"] != source_sha or methods["source_sha256"] != source_sha
            or methods["methods"]["PROPOSED"]["state"] != "NOT_READY"):
        raise ValueError("Receipt A archive association refused.")

    outputs = {}
    for name in BASELINES:
        record = methods["methods"][name]["receipt_output"]
        members = {key: value for key, value in record.items() if key != "output_stage"}
        output = decode(ReceiptOutput, members)
        if (canonical_bytes(asdict(output)) != canonical_bytes(record)
                or canonical_bytes(record["source_evidence"]) != canonical_bytes(source)):
            raise ValueError(f"Saved {name} output does not round-trip or bind to the common source.")
        outputs[name] = output
    return source_sha, outputs


def read_reference(path, sha):
    packet = read_private(path, sha)
    if (packet["capture_id"], packet["original_sha256"], packet["source"]) != (
            RECEIPT_ID, ORIGINAL_SHA, "INDEPENDENT_IMAGE"):
        raise ValueError("Independent reference capture association refused.")
    reference = finalized_reference(packet["reference"])
    if reference.receipt_id != RECEIPT_ID or not reference.items:
        raise ValueError("Reference requires Receipt A and a complete purchased-row inventory.")
    if any(row.description.availability is not ReferenceAvailability.AVAILABLE for row in reference.items):
        raise ValueError("The matcher requires a printed description on every reference row.")
    threshold = decode(Fraction, packet["matcher_threshold"])
    _check_threshold(threshold)
    return reference, ComparisonRules(**packet["comparison_rules"]), threshold


def compare_saved(name, output, source_sha, reference, rules, threshold):
    ordinals = tuple((row.row_id, i) for i, row in enumerate(output.items))
    provenance = PredictionProvenance("ocr", source_sha, "receipt-a-development-v1")
    prediction = _adapt_structured_output(output, provenance=provenance, row_ordinals=ordinals, state_detail=None)
    prediction_sha = digest(canonical_bytes(asdict(prediction)))
    order = PredictionOrder(prediction_sha, name, prediction.runtime_receipt_id, provenance.recorder_version,
                            ARCHIVE_SHA["methods.json"], output.extractor_version, tuple(key for key, _ in ordinals),
                            "saved-method-item-order", "validated-saved-item-order")
    order.check(prediction, prediction_sha256=prediction_sha, bundle_id=name)
    rows, pairs = align_prediction_fields(prediction, reference, order, threshold)
    fields, details = [], []
    for pred, ref in pairs:
        value = pred.value if pred is not None else None
        truth = reference_value(ref, rules) if ref is not None else None
        if ref is None:
            match = Match.NOT_APPLICABLE if value is None else Match.UNMATCHED_PREDICTION
        elif truth is None:
            match = Match.REFERENCE_UNAVAILABLE
        elif value is None:
            match = Match.MISSED_REFERENCE
        else:
            match = Match.CORRECT if field_correct(ref, value, truth, rules) else Match.INCORRECT
        unit = "p:" + pred.runtime_field_id if pred is not None else "r:" + ref.field_id
        field = AlignedField(unit, pred.field_name if ref is None else ref.field_name, match)
        fields.append(field)
        details.append(dict(unit_id=unit, role=field.field_name, match=match,
                            prediction_field_id=None if pred is None else pred.runtime_field_id,
                            prediction_status=None if pred is None else pred.status,
                            prediction_absence_reason=None if pred is None else pred.unresolved_reason,
                            reference_field_id=None if ref is None else ref.field_id,
                            reference_row_id=None if ref is None else ref.item_row_id))
    counts = _field_counts(fields)
    return dict(prediction_sha256=prediction_sha, extraction_status=output.extraction_status,
                rows=asdict(rows), fields=details, counts=asdict(counts), f1=asdict(counts.f1))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Validate inputs without comparison or output.")
    parser.add_argument("--reference-sha256", help="SHA-256 of the finalized reference and frozen rules packet.")
    args = parser.parse_args(argv)
    if not args.check and not args.reference_sha256:
        parser.error("Evaluation requires --reference-sha256.")
    phase = "archive"
    try:
        source_sha, outputs = read_saved()
        path = SESSION.parent / "receipt-a-reference.json"
        phase = "reference"
        if args.check and not args.reference_sha256:
            print("DEVELOPMENT ONLY | ARCHIVE_OK | " +
                  ("REFERENCE_PIN_REQUIRED" if path.exists() else "INDEPENDENT_REFERENCE_ABSENT"))
            return 0
        reference, rules, threshold = read_reference(path, args.reference_sha256)
        if args.check:
            print("DEVELOPMENT ONLY | ARCHIVE_OK | REFERENCE_OK")
            return 0
        phase = "comparison"
        with unicode_matcher(UNICODE_PYTHON) as unicode_profile:
            results = {name: compare_saved(name, output, source_sha, reference, rules, threshold)
                       for name, output in outputs.items()}
        results["PROPOSED"] = {"status": "NOT_READY", "scored": False}
        phase = "output"
        artifact = write_artifact(SESSION, OUTPUT_NAME, dict(
            scope="DEVELOPMENT ONLY", receipt_id=RECEIPT_ID, source_sha256=source_sha,
            archive_sha256=ARCHIVE_SHA, reference_packet_sha256=args.reference_sha256, rules_sha256=rules.sha256,
            matcher_threshold=str(threshold), unicode_profile=unicode_profile, methods=results))
        print("DEVELOPMENT ONLY | EVALUATION_COMPLETE", artifact["path"], artifact["sha256"])
        return 0
    except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
        print("DEVELOPMENT ONLY | EVALUATION_REFUSED", phase, type(error).__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

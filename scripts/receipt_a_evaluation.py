"""Development-only field comparison for an independently annotated Receipt A."""
from dataclasses import asdict
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

from evaluation.prediction_adapters import (
    adapt_b1_result_to_prediction_receipt, adapt_b2_result_to_prediction_receipt,
    adapt_b3_result_to_prediction_receipt,
)
from evaluation.prediction_schema import PredictionProvenance
from evaluation.reference_intake_v1 import finalized_reference
from evaluation.research_alignment_v1 import PredictionOrder
from evaluation.research_comparison_v1 import ComparisonRules, align_prediction_fields, field_correct, reference_value
from evaluation.research_metrics_v0 import AlignedField, Match, _field_counts
from evaluation.research_runner_v0 import canonical_bytes
from evaluation.research_runtime import unicode_matcher


UNICODE_PYTHON = Path(__file__).resolve().parents[1] / ".cache/research-python-3.14.4/python.exe"
ADAPTERS = {"B1": adapt_b1_result_to_prediction_receipt, "B2": adapt_b2_result_to_prediction_receipt,
            "B3": adapt_b3_result_to_prediction_receipt}


def _compare(name, result, source_sha, reference, rules, threshold):
    output = result.receipt_output
    ordinals = () if output is None else tuple((row.row_id, i) for i, row in enumerate(output.items))
    prediction = ADAPTERS[name](result, provenance=PredictionProvenance(
        "ocr", source_sha, "receipt-a-development-v1"), row_ordinals=ordinals,
        state_detail="SOURCE_EVIDENCE_INSUFFICIENT" if output is None else None)
    rows_in_order = sorted(prediction.rows, key=lambda row: row.output_ordinal)
    ids = tuple(row.runtime_row_id for row in rows_in_order)
    prediction_sha = sha256(canonical_bytes(asdict(prediction))).hexdigest()
    order = PredictionOrder(prediction_sha, name, prediction.runtime_receipt_id,
                            prediction.provenance.recorder_version, prediction_sha, name, ids,
                            "extractor-item-order", "prediction-adapter-output-ordinals")
    matches, pairs = align_prediction_fields(prediction, reference, order, threshold)
    fields = []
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
        fields.append(AlignedField(unit, pred.field_name if ref is None else ref.field_name, match))
    counts = _field_counts(fields)
    return dict(prediction_sha256=prediction_sha, rows=matches, fields=fields, counts=counts, f1=counts.f1)


def evaluate_development(path, receipt_id, original_sha, source_sha, results, session):
    if not path.exists():
        return dict(status="BLOCKED", reason="INDEPENDENT_RECEIPT_A_REFERENCE_PACKET_ABSENT")
    if source_sha is None or not session.controls_valid():
        return dict(status="BLOCKED", reason="COMMON_OCR_OR_ACTIVE_SESSION_UNAVAILABLE")
    try:
        if path.is_symlink() or path.resolve() != path:
            raise ValueError("Reference custody")
        with path.open("rb") as stream:
            raw = stream.read(512 * 1024 + 1)
        if len(raw) > 512 * 1024:
            raise ValueError("Reference packet too large")
        packet = json.loads(raw)
        if (packet["capture_id"], packet["original_sha256"], packet["source"]) != (
                receipt_id, original_sha, "INDEPENDENT_IMAGE"):
            raise ValueError("Reference capture association")
        reference = finalized_reference(packet["reference"])
        if reference.receipt_id != receipt_id or not reference.items:
            raise ValueError("Complete reference row inventory required")
        rules = ComparisonRules(**packet["comparison_rules"])
        threshold = Fraction(packet["matcher_threshold"])
        with unicode_matcher(UNICODE_PYTHON):
            methods = {name: _compare(name, results[name], source_sha, reference, rules, threshold)
                       if results[name] is not None else {"status": "NO_OUTPUT"} for name in ADAPTERS}
        if not session.controls_valid():
            return dict(status="BLOCKED", reason="SESSION_ENDED_DURING_COMPARISON")
    except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
        return dict(status="BLOCKED", reason="REFERENCE_OR_COMPARISON_INPUT_REFUSED", category=type(error).__name__)
    methods["PROPOSED"] = {"status": "NO_OUTPUT" if results["PROPOSED"] is None else results["PROPOSED"].state.value}
    return dict(status="DEVELOPMENT_COMPARISON", reference_packet_sha256=sha256(raw).hexdigest(),
                source_sha256=source_sha, rules_sha256=rules.sha256, matcher_threshold=str(threshold), methods=methods)

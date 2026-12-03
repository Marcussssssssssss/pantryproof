"""Exercise candidate construction on the fitting complement before label release."""

import argparse
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path

from evaluation.research_files import decode, read_json, write_artifact, pin_bytes
from pipeline.contracts import OutputStage
from pipeline.layout_b2 import B2ExtractionResult
from pipeline.proposed.receipt_correction_v1 import ReceiptMethodConfig, correct_receipt_v1
from pipeline.proposed.receipt_research_v1 import policy_candidate_evidence
from pipeline.proposed.receipt_resources_v1 import decode_receipt_resources


def run(index_pin, target):
    root = Path(__file__).resolve().parents[1]
    index = read_json(index_pin)
    train = index["partitions"]["TRAINING"]
    audit = read_json(train["audit"])
    pins = read_json(train["b2_intermediates"])
    template = root / "config/research_study.template.json"
    settings = json.loads(template.read_bytes())
    resource = settings["resources"]["snapshot"].copy()
    resource["path"] = root / resource["path"]
    resources = decode_receipt_resources(pin_bytes(resource), discrepancy_rule=None)
    options = settings["correction"]
    config = ReceiptMethodConfig(**{**options, "confidence_floor": Decimal(options["confidence_floor"])})
    if audit.keys() != pins.keys() or Counter(a["status"] for a in audit.values()) != {
        "FITTING_EXCLUDED": 17, "NO_STRUCTURED_B2": 3, "PARITY_VERIFIED": 66,
    }:
        raise ValueError("Unexpected TRAINING reconstruction or exclusion ledger.")
    fields, admitted, alternatives = Counter(), Counter(), Counter()
    original_gates, alternative_gates, alternative_reasons = Counter(), Counter(), Counter()
    fields_with_alternatives = 0
    for key, row in sorted(audit.items()):
        if row["status"] != "PARITY_VERIFIED":
            if pins[key] is not None:
                raise ValueError("Unexpected intermediate for an excluded or nonstructured receipt.")
            continue
        if pins[key]["sha256"] != row["intermediate_sha256"]:
            raise ValueError("Intermediate differs from its parity ledger.")
        raw = read_json(pins[key])
        if raw["receipt_output"].pop("output_stage") != OutputStage.PRE_REVIEW_AUTOMATIC.value:
            raise ValueError("Expected a pre-review intermediate.")
        b2 = decode(B2ExtractionResult, raw)
        if b2.receipt_output.receipt_id != key:
            raise ValueError("B2 receipt identity mismatch.")
        correction = correct_receipt_v1(b2, resources=resources, config=config, region=settings["resources"]["region"])
        candidates = policy_candidate_evidence(correction)
        for field in correction.fields:
            role = field.original.field_name.value
            records = candidates[field.original.field_id]
            original_gates[field.c0.audit_status.value if field.c0.audit_status else field.c0.limit_status.value] += 1
            fields_with_alternatives += len(field.candidates) > 1
            for candidate in field.candidates[1:]:
                state = candidate.audit_status.value if candidate.audit_status else candidate.limit_status.value
                alternative_gates[state] += 1
                alternative_reasons.update(candidate.constraint_reasons)
            fields[role] += 1
            admitted[role] += sum(c.admitted for c in records)
            alternatives[role] += sum(c.admitted and not c.is_original for c in records)
    result = {
        "purpose": "Reference-blind development preflight using template correction limits and terminology only",
        "partition": "TRAINING", "fitting_receipts": 69, "structured_receipts": 66,
        "nonstructured_receipts": 3, "alignment_excluded": 17, "b2_index_sha256": index_pin["sha256"],
        "resource_sha256": resource["sha256"], "price_rule": None, "correction": options,
        "field_instances": fields, "admitted_candidates": admitted, "admitted_alternatives": alternatives,
        "fields_with_alternatives": fields_with_alternatives, "original_gate_counts": original_gates,
        "alternative_gate_counts": alternative_gates, "alternative_constraint_reasons": alternative_reasons}
    write_artifact(target, "training-candidate-preflight.json", result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("sha256")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run({"path": args.index, "sha256": args.sha256}, args.output)

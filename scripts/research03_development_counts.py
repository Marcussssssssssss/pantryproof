"""Aggregate frozen development decisions and audit fitting-only resource key coverage."""

import argparse
from collections import Counter
import csv
from io import StringIO
from pathlib import Path

from evaluation.research_comparison_v1 import _decode_output
from evaluation.research_files import digest, pin_bytes, read_json, read_manifest, write_artifact
from evaluation.research_runner_v0 import canonical_bytes
from pipeline.contracts import PolicyState, ReceiptFieldName
from pipeline.proposed.receipt_resources_v1 import decode_receipt_resources


def collect(release, snapshot, out):
    binding = read_json({"path": release / "retrospective-baseline-binding.final.json",
                         "sha256": "80fee194cb876b2a8bfed10d4aaf2dd627ee43a411306b190b7afc62546df206"})
    manifest = read_manifest(binding["manifest"])
    excluded = set(manifest.fitting_exclusion_evidence.excluded_receipt_ids)
    resource_sha = "47f224c9a020cfa31f5692f3289f14e5080638ab777a2683900ca3beda18dda6"
    terms = decode_receipt_resources(pin_bytes({"path": snapshot, "sha256": resource_sha}),
                                     discrepancy_rule=None).terminology
    resource = dict.fromkeys(("eligible_fitting_receipts", "structured_receipts", "exact_outlet_receipts",
                              "emitted_item_rows", "exact_pantry_product_rows", "rows_with_both_keys"), 0)
    table = []
    for role in ("TRAINING", "VALIDATION"):
        accepted = binding["verified_evaluator_partitions"][role]
        pred_pin = accepted["pins"]["predictions"]
        packet = read_json(pred_pin)
        membership = {r.receipt_id for r in manifest.receipts if r.partition_id == role}
        for method in packet["methods"]:
            name = method["scope"]["system_id"]
            if (digest(canonical_bytes(method)) != accepted["methods"][name]["evaluator_method_sha256"]
                    or method["scope"]["partition_id"] != role or packet.get("held_out_freeze_sha256") is not None):
                raise ValueError("Development method binding mismatch.")
            outputs = [_decode_output(row) for row in method["outputs"]]
            if len(outputs) != len(membership) or {o.prediction.runtime_receipt_id for o in outputs} != membership:
                raise ValueError("Development population mismatch.")
            states = Counter(o.disposition.state for o in outputs)
            pantry = [d for o in outputs for d in o.decisions if d.pantry_relevant]
            reviewed = sum(d.state is PolicyState.REVIEW_REQUIRED for d in pantry)
            count = len(outputs)
            table.append({
                "partition": role, "method": name, "eligible_receipts": count,
                "structured_receipts": sum(o.prediction.structured_output_present for o in outputs),
                "automatic_receipts": states[PolicyState.AUTO_RESOLVED],
                "automatic_coverage": states[PolicyState.AUTO_RESOLVED] / count,
                "review_disposition_receipts": states[PolicyState.REVIEW_REQUIRED],
                "fallback_receipts": states[PolicyState.FALLBACK_NO_UPDATE], "failed_receipts": states[PolicyState.FAILED],
                "emitted_pantry_field_decisions": len(pantry), "review_required_field_decisions": reviewed,
                "field_review_fraction": reviewed / len(pantry) if pantry else None,
                "prediction_sha256": pred_pin["sha256"], "bundle_id": method["bundle_id"]})
            if role != "TRAINING" or name != "B2":
                continue
            for output in outputs:
                pred = output.prediction
                if pred.runtime_receipt_id in excluded:
                    continue
                resource["eligible_fitting_receipts"] += 1
                if not pred.structured_output_present:
                    continue
                resource["structured_receipts"] += 1
                store, = (f for f in pred.receipt_fields if f.field_name is ReceiptFieldName.STORE_NAME)
                outlet = terms.retailer_id(store.value)
                resource["exact_outlet_receipts"] += int(outlet is not None)
                for item in pred.rows:
                    desc, = (f for f in item.fields if f.field_name is ReceiptFieldName.ITEM_DESCRIPTION)
                    product = bool(desc.value and terms.pantry_matches(desc.value, outlet))
                    resource["emitted_item_rows"] += 1
                    resource["exact_pantry_product_rows"] += int(product)
                    resource["rows_with_both_keys"] += int(product and outlet is not None)
    if len(table) != 6 or resource["eligible_fitting_receipts"] != 69:
        raise ValueError("Incomplete development outputs.")
    csv_buffer = StringIO(newline="")
    writer = csv.DictWriter(csv_buffer, fieldnames=table[0].keys())
    writer.writeheader()
    writer.writerows(table)
    write_artifact(out, "baseline-development-dispositions.csv", csv_buffer.getvalue().encode())
    write_artifact(out, "training-resource-applicability.json", {
        "population": "TRAINING fitting complement, frozen B2 c0", "snapshot_sha256": resource_sha,
        "terminology_reference": terms.reference, "counts": resource})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    collect(args.release, Path(__file__).resolve().parents[1] / "resources/receipt_pricecatcher_kl_v1.json", args.output)

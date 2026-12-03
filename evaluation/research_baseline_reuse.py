"""Import frozen development baselines and prepare receipt-bound B2 inputs for fit."""
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import json
from time import perf_counter_ns

from evaluation.manifest_schema import PartitionRole
from evaluation.prediction_adapters import adapt_b2_result_to_prediction_receipt
from evaluation.prediction_schema import EvaluationRunScope, PredictionBundle, PredictionProvenance
from evaluation.prediction_validation import validate_prediction_bundle
from evaluation.research_comparison_v1 import _decode_output, manifest_digest
from evaluation.research_files import decode, digest, pin_bytes, read_json, read_ocr, write_artifact
from evaluation.research_runner_v0 import FrozenPredictions, canonical_bytes, source_digest
from pipeline.contracts import OutputStage
from pipeline.layout_b2 import B2ExtractionResult, EXTRACTOR_VERSION, extract_b2


def prediction_order_evidence(frozen):
    payload = json.loads(frozen.payload)
    return {"prediction_sha256": frozen.sha256, "bundles": [
        {"bundle_id": method["bundle_id"], "scope": method["scope"], "prediction_rows": [{
            "receipt_id": output["prediction"]["runtime_receipt_id"],
            "provenance": output["prediction"]["provenance"],
            "rows": [{"row_id": row["runtime_row_id"], "ordinal": row["output_ordinal"]}
                     for row in output["prediction"]["rows"]],
        } for output in method["outputs"]]} for method in payload["methods"]
    ]}


@dataclass
class ImportedBaselines:
    methods: dict
    origins: dict
    ocr: tuple
    b2_inputs: dict
    intermediate_pins: dict
    intermediates: dict
    audit: dict


def import_partition(manifest, role, scopes, eligible, data, configuration):
    if role not in (PartitionRole.TRAINING, PartitionRole.VALIDATION):
        raise ValueError("Fit imports only development partitions.")
    partition, = (p.partition_id for p in manifest.partitions if p.role is role)
    expected = {s.system_id: s for s in scopes}
    if set(expected) != {"B1", "B2", "B3"} or any(s.partition_id != partition for s in scopes):
        raise ValueError("Expected the three development baseline scopes.")
    # Native baseline exports contain all three methods. Separate method exports may
    # instead be pinned independently. Both forms preserve their original bytes.
    separate = "baseline_batches" in data
    batches = data["baseline_batches"] if separate else {None: data}
    if separate and set(batches) != set(expected):
        raise ValueError("Supply exactly three pinned baseline batches per partition.")
    sources = read_ocr(data["ocr"], eligible)
    ocr = {item.source.receipt_id: item for item in sources}
    hashes = {key: value.approved_sha256 for key, value in ocr.items()}
    statuses = {key: value.source.processing_status.value for key, value in ocr.items()}
    methods, origins = {}, {}
    for system, pins in batches.items():
        frozen = FrozenPredictions(pin_bytes(pins["predictions"]))
        payload = json.loads(frozen.payload)
        if (canonical_bytes(payload) != frozen.payload or payload["schema"] != "research-predictions-v0"
                or payload.get("held_out_freeze_sha256") is not None
                or payload["manifest_sha256"] != manifest_digest(manifest)
                or payload["configuration_sha256"] != configuration
                or hashes != payload["ocr_sha256_by_receipt"] or statuses != payload["ocr_status_by_receipt"]):
            raise ValueError("Baseline freeze membership, OCR or configuration mismatch.")
        if read_json(pins["order_witness"]) != prediction_order_evidence(frozen):
            raise ValueError("Baseline order witness differs from its prediction freeze.")
        for method in payload["methods"]:
            scope = decode(EvaluationRunScope, method["scope"])
            name = scope.system_id
            if (name not in expected or name in methods or (separate and name != system)
                    or replace(scope, run_id=expected[name].run_id) != expected[name]):
                raise ValueError("Baseline method or partition scope mismatch.")
            outputs = [_decode_output(row, scope, configuration) for row in method["outputs"]]
            keys = [out.prediction.runtime_receipt_id for out in outputs]
            if len(keys) != len(eligible) or set(keys) != eligible:
                raise ValueError("Incomplete or duplicate baseline terminal population.")
            for key, out in zip(keys, outputs, strict=True):
                if (out.prediction.provenance.source_record_reference != hashes[key]
                        or out.disposition.gate_result != ocr[key].source.gate_result):
                    raise ValueError("Baseline output does not bind its original OCR or gate.")
            bundle = PredictionBundle(method["bundle_id"], scope, tuple(out.prediction for out in outputs),
                                      PredictionProvenance("configuration", configuration, "research-runner-v0"))
            validate_prediction_bundle(bundle, manifest=manifest)
            methods[name] = method
            origins[name] = {"predictions": pins["predictions"], "order_witness": pins["order_witness"],
                             "configuration_sha256": configuration, "method_sha256": digest(canonical_bytes(method)),
                             "bundle_id": bundle.bundle_id, "terminal_count": len(keys)}
    if set(methods) != set(expected) or len({m["bundle_id"] for m in methods.values()}) != 3:
        raise ValueError("Expected three complete, distinct baseline bundles.")
    intermediate_pins = read_json(data["b2_intermediates"])
    if not isinstance(intermediate_pins, dict) or intermediate_pins.keys() != eligible:
        raise ValueError("The pinned B2 availability inventory must cover the entire partition.")
    return ImportedBaselines(methods, origins, sources,
                             {**data, "predictions": origins["B2"]["predictions"]},
                             intermediate_pins, {}, {})


def prepare_intermediates(batch, excluded, folder):
    sources = {item.source.receipt_id: item for item in batch.ocr}
    for record in batch.methods["B2"]["outputs"]:
        accepted = _decode_output(record).prediction
        key = accepted.runtime_receipt_id
        item = sources[key]
        pin = batch.intermediate_pins[key]
        if key in excluded or not accepted.structured_output_present:
            batch.audit[key] = {"status": "FITTING_EXCLUDED" if key in excluded else "NO_STRUCTURED_B2",
                                "execution_state": accepted.execution_state.value,
                                "source_sha256": item.approved_sha256, "state_detail": accepted.state_detail}
            continue
        if key in batch.audit:
            raise ValueError("A B2 intermediate has already been attempted for this receipt.")
        audit = {"source_sha256": item.approved_sha256, "accepted_batch": batch.origins["B2"]["predictions"],
                 "accepted_prediction_sha256": digest(canonical_bytes(asdict(accepted))),
                 "extractor": EXTRACTOR_VERSION, "input_pin": pin,
                 "started_utc": datetime.now(timezone.utc).isoformat(),
                 "operation": "RECONSTRUCT" if pin is None else "REUSE"}
        batch.audit[key] = audit
        start = perf_counter_ns()
        if pin is None:
            result = extract_b2(item.source)
        else:
            raw = read_json(pin)
            # output_stage is a derived, init=False field of ReceiptOutput.
            output = raw["receipt_output"]
            if output is None or output.pop("output_stage") != OutputStage.PRE_REVIEW_AUTOMATIC.value:
                raise ValueError("Pinned B2 intermediate lacks its original pre-review output.")
            result = decode(B2ExtractionResult, raw)
            if (source_digest(result.receipt_output.source_evidence) != item.approved_sha256
                    or result.receipt_output.extractor_version != EXTRACTOR_VERSION):
                raise ValueError("Pinned B2 intermediate has different OCR or extractor identity.")
            result = replace(result, receipt_output=replace(result.receipt_output, source_evidence=item.source))
        rows = result.receipt_output.items if result.receipt_output else ()
        prediction = adapt_b2_result_to_prediction_receipt(
            result, provenance=accepted.provenance,
            row_ordinals=tuple((row.row_id, i) for i, row in enumerate(rows)),
            state_detail=None if result.receipt_output else "SOURCE_EVIDENCE_INSUFFICIENT")
        audit.update(elapsed_ns=perf_counter_ns() - start,
                     intermediate_sha256=digest(canonical_bytes(asdict(result))),
                     prediction_sha256=digest(canonical_bytes(asdict(prediction))))
        if audit["prediction_sha256"] != audit["accepted_prediction_sha256"] or prediction != accepted:
            audit["status"] = "PARITY_MISMATCH"
            evidence = write_artifact(folder, "b2-parity-mismatch.json", {
                "receipt_id": key, "audit": audit, "accepted": record["prediction"],
                "observed": asdict(prediction), "intermediate": asdict(result)})
            raise ValueError(f"B2 parity mismatch for {key}; saved both outputs at {evidence['path']}")
        audit["status"] = "PARITY_VERIFIED"
        batch.intermediates[key] = result

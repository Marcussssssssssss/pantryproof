"""Build a separate evaluator view of the six pinned research03 public-extractor batches."""
import argparse
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from evaluation.manifest_schema import PartitionRole
from evaluation.prediction_adapters import _adapt_field
from evaluation.prediction_schema import PredictionBundle, PredictionProvenance, PredictionReceipt
from evaluation.prediction_validation import validate_prediction_bundle
from evaluation.research_baseline_reuse import prediction_order_evidence
from evaluation.research_comparison_v1 import _decode_output, manifest_digest
from evaluation.research_files import decode, digest, read_json, read_manifest, read_ocr, write_artifact
from evaluation.research_runner_v0 import FrozenPredictions, SystemOutput, _frozen_output, canonical_bytes
from evaluation.research_workflow import _execution, _scopes
from pipeline.baseline_b3 import B3Candidate, B3Diagnostic, B3FieldTransformation, B3RuleEvent, B3RuleOutcome, parse_money
from pipeline.contracts import PolicyState, PreResolutionDisposition, ReceiptFieldName


def require(condition, message):
    if not condition:
        raise ValueError(message)


def index(rows, key):
    result = {row[key]: row for row in rows}
    require(len(result) == len(rows), f"Duplicate {key} in producer evidence.")
    return result


def fields(prediction):
    return prediction.receipt_fields + tuple(field for row in prediction.rows for field in row.fields)


def b3_traces(raw, pred, upstream, decisions, source):
    require(set(raw) == {"field_transformations", "rule_events", "candidates", "diagnostics"},
            "Unknown or missing B3 evidence collection.")
    relations = index(raw["field_transformations"], "field_id")
    events = index(raw["rule_events"], "event_id")
    index(raw["diagnostics"], "diagnostic_id")
    tokens = {t.token_id: t.original_text for t in source.tokens}
    original = {f.runtime_field_id: f for f in fields(upstream)}
    final_fields = {f.runtime_field_id: f for f in fields(pred)}
    require(pred.structured_output_present and upstream.structured_output_present
            and relations.keys() == original.keys() == final_fields.keys(),
            "B3 transformations must cover the original and transformed fields.")
    candidates = {}
    for candidate in raw["candidates"]:
        typed = decode(B3Candidate, candidate)
        identity = (typed.target_field_id, typed.value)
        require(typed.target_field_id in relations and identity not in candidates
                and set(typed.source_token_ids) <= set(original[typed.target_field_id].source_token_ids),
                "B3 candidate target, identity or support mismatch.")
        candidates[identity] = candidate
    current_values = {key: field.value for key, field in original.items()}
    for position, event in enumerate(events.values()):
        typed = decode(B3RuleEvent, event)
        require(typed.sequence == position and set(typed.target_field_ids) <= relations.keys(),
                "B3 event identity or sequence mismatch.")
        if typed.outcome not in (B3RuleOutcome.CANDIDATE_APPLIED, B3RuleOutcome.REPRESENTATION_CHANGED):
            continue
        require(len(typed.target_field_ids) == len(typed.original_values) == len(typed.resulting_values) == 1,
                "Incomplete B3 value transformation.")
        key, = typed.target_field_ids
        before, = typed.original_values
        after, = typed.resulting_values
        require(typed.event_id in relations[key]["event_ids"], "B3 transformation event mismatch.")
        require(before is not None and before == current_values[key], "B3 event original value mismatch.")
        require(after is not None and after != before, "Contradictory B3 value transformation.")
        final = final_fields[key]
        if typed.outcome is B3RuleOutcome.CANDIDATE_APPLIED:
            candidate = candidates.get((key, final.value))
            require(typed.candidate_values == (final.value,) and candidate is not None
                    and candidate["source_slices"] == event["source_slices"],
                    "Applied B3 event differs from its candidate.")
            require(after == final.value, "B3 event resulting value mismatch.")
        else:
            require(before == original[key].value, "B3 event original value mismatch.")
            # The frozen producer normalizes money before applying a source-backed candidate.
            if after != final.value:
                require(final.field_name in (ReceiptFieldName.UNIT_PRICE, ReceiptFieldName.LINE_TOTAL,
                                             ReceiptFieldName.RECEIPT_TOTAL)
                        and parse_money(before).normalized_value == after, "B3 event resulting value mismatch.")
        current_values[key] = after
    for diagnostic in raw["diagnostics"]:
        typed = decode(B3Diagnostic, diagnostic)
        require(set(typed.field_ids) <= relations.keys() and set(typed.source_token_ids) <= tokens.keys(),
                "Unknown B3 diagnostic field or token.")
    for record in [*events.values(), *raw["candidates"]]:
        for part in record["source_slices"]:
            text = tokens[part["token_id"]]
            require(0 <= part["start"] < part["end"] <= len(text)
                    and text[part["start"]:part["end"]] == part["text"], "B3 source slice mismatch.")
    traces, paired = [], []
    for decision, final in zip(decisions, fields(pred), strict=True):
        key = final.runtime_field_id
        relation = decode(B3FieldTransformation, relations[key])
        require(_adapt_field(relation.original_field) == original[key]
                and _adapt_field(relation.transformed_field) == final, "B3 transformation prediction mismatch.")
        linked = [events[event_id] for event_id in relation.event_ids]
        require(len(linked) == len(set(relation.event_ids))
                and all(key in event["target_field_ids"] for event in linked), "B3 transformation event mismatch.")
        require(current_values[key] == final.value, "B3 event resulting value mismatch.")
        trace = canonical_bytes({
            "field_id": key, "source": pred.provenance.source_record_reference,
            "original_value": original[key].value, "prediction": final.value,
            "source_token_ids": relation.original_field.source_token_ids,
            "events": linked, "candidates": [c for c in raw["candidates"] if c["target_field_id"] == key],
            "diagnostics": [d for d in raw["diagnostics"] if key in d["field_ids"]],
        })
        paired.append(replace(decision, original_value=original[key].value, decision_evidence_sha256=digest(trace)))
        traces.append(trace.decode())
    return tuple(paired), tuple(traces)


def convert_record(native, runtime, item, scope, execution, upstream):
    pred = decode(PredictionReceipt, native["prediction"])
    key = pred.runtime_receipt_id
    source = item.source
    terminal = native["terminal_disposition"]
    structured = pred.structured_output_present
    b3 = scope.system_id == "B3" and structured
    expected = {"terminal_disposition", "prediction", "pre_resolution_disposition"}
    require(set(native) == (expected | {"b3_evidence"} if b3 else expected), "Unexpected native output fields.")
    require(runtime["receipt_id"] == key == source.receipt_id
            and runtime["ocr_sha256"] == pred.provenance.source_record_reference == item.approved_sha256
            and runtime["ocr_status"] == source.processing_status.value
            and terminal == runtime["terminal_disposition"] == pred.execution_state.value
            and runtime["reason"] == pred.state_detail, "Native receipt, OCR, terminal or execution mismatch.")
    require(all(set(f.source_token_ids) <= source.token_ids for f in fields(pred)), "Unknown prediction OCR token.")
    actual = native["pre_resolution_disposition"]
    if structured:
        require(actual is None and terminal == "STRUCTURED_OUTPUT" and runtime["method_invoked"] is True
                and source.gate_result.decision.value == "SUFFICIENT" and runtime["ocr_status"] == "OCR_COMPLETED"
                and runtime["method_error"] is None, "Contradictory structured native output.")
        common = execution.completeness
        decisions = common.baseline_decisions(pred)
        issues = common.issues(pred)
        traces = ()
        if b3:
            decisions, traces = b3_traces(native["b3_evidence"], pred, upstream, decisions, source)
        review = issues or any(d.state is PolicyState.REVIEW_REQUIRED for d in decisions)
        state = PolicyState.REVIEW_REQUIRED if review else PolicyState.AUTO_RESOLVED
        result = SystemOutput(pred, PreResolutionDisposition(state, source.gate_result), decisions, issues, traces)
    else:
        require(terminal == "EXECUTION_FAILED" and pred.state_detail in ("OCR_FAILED", "METHOD_PRE_RESOLUTION_FAILURE"),
                "Unsupported native terminal disposition.")
        failed_ocr = pred.state_detail == "OCR_FAILED"
        disposition = decode(PreResolutionDisposition, actual)
        require(disposition.state is PolicyState.FAILED and disposition.failure_stage.value == "PRE_RESOLUTION"
                and disposition.failure_reason == pred.state_detail and disposition.gate_result == source.gate_result
                and runtime["method_invoked"] is (not failed_ocr)
                and runtime["ocr_status"] == ("OCR_FAILED" if failed_ocr else "OCR_COMPLETED")
                and source.gate_result.decision.value == ("INSUFFICIENT" if failed_ocr else "SUFFICIENT")
                and (runtime["method_error"] is None) == failed_ocr, "Contradictory native failure.")
        result = SystemOutput(pred, disposition)
    view = _frozen_output(result, scope, execution.sha256)
    require(canonical_bytes(view["prediction"]) == canonical_bytes(native["prediction"]),
            "Prediction projection changed original evidence.")
    if not structured:
        require(canonical_bytes(view["disposition"]) == canonical_bytes(actual), "Failure disposition changed.")
    _decode_output(view, scope, execution.sha256)
    return view


def partition_view(manifest, study, execution, role, pins):
    require(role in (PartitionRole.TRAINING, PartitionRole.VALIDATION), "Only development partitions are authorized.")
    scopes, eligible = _scopes(manifest, study, role, pins["run_id"])
    if role is PartitionRole.TRAINING:
        require(set(manifest.alignment_subset.receipt_ids) <= eligible, "Alignment subset outside the training cohort.")
    packet = read_json(pins["predictions"])
    witness = read_json(pins["order_witness"])
    runtime = read_json(pins["execution_record"])
    require(packet["schema"] == "research03-public-extractor-predictions-v1"
            and runtime["schema"] == "research03-public-extractor-execution-v1"
            and runtime["policy_state"] == "NATIVE_OUTPUT_ONLY" and runtime["partition"] == role.value
            and packet["baseline_freeze_reference"] == runtime["baseline_freeze_reference"] == study["baseline_freeze_reference"]
            and packet["authority"] == runtime["authorization_references"] and packet["authority"],
            "Native contract, authorization or freeze mismatch.")
    for key in ("predictions", "order_witness", "ocr", "ocr_hashes"):
        require(runtime[key]["sha256"] == pins[key]["sha256"], f"Execution record {key} pin mismatch.")
    # The witness refers to the producer file bytes, including its original serialization.
    expected_witness = prediction_order_evidence(FrozenPredictions(canonical_bytes(packet)))
    expected_witness["prediction_sha256"] = pins["predictions"]["sha256"]
    require(canonical_bytes(witness) == canonical_bytes(expected_witness), "Producer order witness mismatch.")
    ocr = {i.source.receipt_id: i for i in read_ocr(pins["ocr"], eligible)}
    hashes = {k: i.approved_sha256 for k, i in ocr.items()}
    require(packet["ocr_sha256_by_receipt"] == read_json(pins["ocr_hashes"]) == hashes, "Common OCR map mismatch.")
    expected = {s.system_id: s for s in scopes}
    batches = index(runtime["batches"], "bundle_id")
    methods = index(packet["methods"], "bundle_id")
    require(len(methods) == 3 and methods.keys() == batches.keys()
            and {m["scope"]["system_id"] for m in methods.values()} == expected.keys(), "Expected three baseline batches.")
    b2, = (m for m in methods.values() if m["scope"]["system_id"] == "B2")
    upstream = index([o["prediction"] for o in b2["outputs"]], "runtime_receipt_id")
    converted, audit, counts = [], [], Counter()
    for batch_id, method in methods.items():
        name = method["scope"]["system_id"]
        scope = expected[name]
        batch = batches[batch_id]
        require(method["scope"] == asdict(scope) and name == batch["system_id"]
                and batch_id == "bundle-" + digest(canonical_bytes(scope.identity_key)), "Batch scope or ID mismatch.")
        keys = [o["prediction"]["runtime_receipt_id"] for o in method["outputs"]]
        require(len(keys) == batch["receipt_count"] == len(eligible) and set(keys) == eligible
                and keys == [r["receipt_id"] for r in batch["receipts"]], "Population or receipt order mismatch.")
        outputs, predictions, by_state = [], [], Counter()
        for native, row in zip(method["outputs"], batch["receipts"], strict=True):
            key = row["receipt_id"]
            original = decode(PredictionReceipt, upstream[key]) if name == "B3" else None
            view = convert_record(native, row, ocr[key], scope, execution, original)
            outputs.append(view)
            predictions.append(decode(PredictionReceipt, native["prediction"]))
            by_state[row["terminal_disposition"]] += 1
            counts[row["reason"] or row["terminal_disposition"]] += 1
            audit.append({"bundle_id": batch_id, "receipt_id": key, "producer_terminal": row["terminal_disposition"],
                          "producer_reason": row["reason"], "producer_output_sha256": digest(canonical_bytes(native)),
                          "evaluator_output_sha256": digest(canonical_bytes(view)),
                          "disposition_origin": "EVALUATOR_DERIVED" if row["reason"] is None else "PRODUCER",
                          "decisions_origin": "EVALUATOR_DERIVED" if row["reason"] is None else "NO_DECISIONS",
                          **({"original_b3_evidence": native["b3_evidence"]} if "b3_evidence" in native else {})})
        require(dict(by_state) == batch["terminal_counts"], "Execution terminal counts disagree.")
        bundle = PredictionBundle(batch_id, scope, tuple(predictions),
                                  PredictionProvenance("configuration", execution.sha256, "research-runner-v0"))
        validate_prediction_bundle(bundle, manifest=manifest)
        converted.append({"bundle_id": batch_id, "scope": method["scope"], "outputs": outputs})
    view = FrozenPredictions(canonical_bytes({
        "schema": "research-predictions-v0", "configuration_sha256": execution.sha256,
        "manifest_sha256": manifest_digest(manifest), "ocr_sha256_by_receipt": hashes,
        "ocr_status_by_receipt": {k: i.source.processing_status.value for k, i in ocr.items()}, "methods": converted}))
    return view, audit, counts


def adapt(binding_pin, destination):
    """Publish both development views together from a separately approved pinned binding."""
    binding = read_json(binding_pin)
    require(isinstance(binding["approval_reference"], str) and binding["approval_reference"].strip()
            and set(binding["partitions"]) == {"TRAINING", "VALIDATION"}, "Approved development binding required.")
    study = read_json(binding["study"])
    require(study.get("manifest") in (None, binding["manifest"])
            and study.get("cohort_id") in (None, binding["cohort_id"])
            and isinstance(binding["corpus_approval_reference"], str) and binding["corpus_approval_reference"].strip(),
            "Study contradicts the approved corpus binding.")
    study = {**study, "cohort_id": binding["cohort_id"]}
    manifest = read_manifest(binding["manifest"])
    execution = _execution(study)
    require(manifest_digest(manifest) == binding["manifest_sha256"] and execution.sha256 == binding["configuration_sha256"],
            "Retrospective manifest or ResearchExecution binding mismatch.")
    require(len(manifest.alignment_subset.receipt_ids) == 17 and set(manifest.alignment_subset.receipt_ids)
            == set(manifest.fitting_exclusion_evidence.excluded_receipt_ids), "Expected verified 17-receipt exclusion.")
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    totals = Counter()
    with TemporaryDirectory(dir=destination.parent) as scratch:
        staged = Path(scratch) / "views"
        staged.mkdir()
        for role, n in ((PartitionRole.TRAINING, 86), (PartitionRole.VALIDATION, 29)):
            pins = binding["partitions"][role.value]
            frozen, audit, counts = partition_view(manifest, study, execution, role, pins)
            require(sum(counts.values()) == 3*n, "Partition size differs from the release.")
            totals.update(counts)
            folder = staged / role.value
            folder.mkdir()
            write_artifact(folder, "baseline_predictions.json", frozen.payload)
            witness = prediction_order_evidence(frozen)
            write_artifact(folder, "baseline_predictions_order_witness.json", witness)
            write_artifact(folder, "derivation.json", {
                "approval_reference": binding["approval_reference"], "binding_sha256": binding_pin["sha256"],
                "original_pins": pins, "manifest_sha256": binding["manifest_sha256"],
                "configuration_sha256": execution.sha256, "derived_packet_sha256": frozen.sha256,
                "derived_witness_sha256": digest(canonical_bytes(witness)), "counts": dict(counts), "records": audit})
        require(totals == {"STRUCTURED_OUTPUT": 332, "OCR_FAILED": 9, "METHOD_PRE_RESOLUTION_FAILURE": 4},
                "Combined terminal population differs from the six accepted batches.")
        staged.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binding", required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    adapt({"path": args.binding, "sha256": args.sha256}, args.out)

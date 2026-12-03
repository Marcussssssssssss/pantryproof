"""Generated verification of the public-extractor adapter. No baseline or fit stage runs."""
from collections import Counter
from dataclasses import asdict, replace
import json
from pathlib import Path

import pytest

from evaluation import research_native_prediction_adapter as adapter
from evaluation.manifest_schema import PartitionRole, serialize_evaluation_manifest
from evaluation.prediction_adapters import _adapt_field, _adapt_row
from evaluation.research_baseline_reuse import import_partition
from evaluation.research_files import read_json
from evaluation.research_runner_v0 import FrozenPredictions, canonical_bytes
from evaluation.research_workflow import _execution, _scopes
from pipeline.contracts import FieldStatus, ReceiptFieldName, ReceiptItemRow, StructuredField
from test_research_baseline_reuse import corpus, generated_record, intermediate
from test_research_workflow import _write


def pinned(path):
    return {"path": str(path), "sha256": adapter.digest(path.read_bytes())}


def enrich_b3(record, source):
    output = intermediate(source).receipt_output
    relations = []
    for f in (output.store_name, output.purchase_date, output.receipt_total):
        relations.append({"field_id": f.field_id, "original_field": asdict(f), "transformed_field": asdict(f),
                          "event_ids": []})
    record["b3_evidence"] = {"field_transformations": relations, "rule_events": [], "candidates": [], "diagnostics": []}


def complete_receipt(native, source, method):
    """One generated purchased row with a source-backed changed B3 line total."""
    key = source.receipt_id
    row_id = key + ":row"
    normalize_money = key.startswith("training-")
    tokens = {t.token_id: t.original_text for t in source.tokens}
    raw_fields = []
    for name, token in (("STORE_NAME", "store"), ("PURCHASE_DATE", "date-value"), ("RECEIPT_TOTAL", "total-value"),
                        ("ITEM_DESCRIPTION", "item1-description"), ("QUANTITY", "item1-quantity"),
                        ("UNIT_PRICE", "item1-unit"), ("LINE_TOTAL", "item1-total")):
        value = tokens[token]
        if name == "LINE_TOTAL":
            value = "RM12.00" if normalize_money else "12.00"
        raw_fields.append(StructuredField(key+":"+name, key, ReceiptFieldName(name), FieldStatus.EXTRACTED, value,
                                          item_row_id=row_id if len(raw_fields) >= 3 else None, source_token_ids=(token,)))
    final = list(raw_fields)
    if method == "B3":
        final[0] = replace(final[0], value=tokens["store"].casefold())
        final[-1] = replace(final[-1], value="11.00")
        target = final[-1].field_id
        part = {"token_id": "item1-total", "start": 0, "end": 5, "text": "11.00"}
        events = [{"event_id": "store-representation", "sequence": 0, "rule_id": "B3-TEXT-NORMALIZE",
                   "outcome": "REPRESENTATION_CHANGED", "target_field_ids": [final[0].field_id],
                   "original_values": [raw_fields[0].value], "resulting_values": [final[0].value],
                   "candidate_values": [], "source_slices": [{"token_id": "store", "start": 0,
                                                               "end": len(tokens["store"]), "text": tokens["store"]}],
                   "message": "generated"}]
        if normalize_money:
            events.append({"event_id": "money-representation", "sequence": 1, "rule_id": "B3-MONEY-PARSE",
                           "outcome": "REPRESENTATION_CHANGED", "target_field_ids": [target],
                           "original_values": [raw_fields[-1].value], "resulting_values": ["12.00"],
                           "candidate_values": [], "source_slices": [part], "message": "generated"})
        events.append({"event_id": "e", "sequence": len(events), "rule_id": "fixture", "outcome": "CANDIDATE_APPLIED",
                       "target_field_ids": [target], "original_values": ["12.00"], "resulting_values": ["11.00"],
                       "candidate_values": ["11.00"], "source_slices": [part], "message": "generated"})
        native["b3_evidence"] = {
            "field_transformations": [{"field_id": f.field_id, "original_field": asdict(prior),
                                      "transformed_field": asdict(f), "event_ids": [event["event_id"] for event in events
                                                                                   if f.field_id in event["target_field_ids"]]}
                                     for prior, f in zip(raw_fields, final, strict=True)],
            "rule_events": events,
            "candidates": [{"target_field_id": target, "value": "11.00", "kind": "DIRECT_MONETARY_SOURCE",
                            "source_slices": [part]}],
            "diagnostics": [{"diagnostic_id": "d", "code": "CORRECTION_APPLIED", "rule_id": "fixture",
                             "field_ids": [target], "source_token_ids": ["item1-total"], "message": "generated"}]}
    native["prediction"].update(receipt_fields=[asdict(_adapt_field(f)) for f in final[:3]],
                                rows=[asdict(_adapt_row(ReceiptItemRow(row_id, key, *final[3:]), 0))],
                                extraction_status="EXTRACTED")


def reseal(folder, pins, packet, runtime, witness=None):
    pins["predictions"] = _write(folder, "native.json", packet)
    if witness is None:
        witness = adapter.prediction_order_evidence(FrozenPredictions(canonical_bytes(packet)))
    pins["order_witness"] = _write(folder, "native-witness.json", witness)
    for k in ("predictions", "order_witness", "ocr", "ocr_hashes"):
        runtime[k] = pins[k]
    pins["execution_record"] = _write(folder, "execution.json", runtime)


@pytest.fixture
def bound(corpus, tmp_path):
    manifest, study, source_request = corpus
    bind = {"approval_reference": "generated-retrospective", "corpus_approval_reference": "generated-corpus",
            "manifest": _write(tmp_path, "manifest.json", serialize_evaluation_manifest(manifest).encode()),
            "manifest_sha256": adapter.manifest_digest(manifest), "cohort_id": study["cohort_id"],
            "configuration_sha256": _execution(study).sha256, "study": _write(tmp_path, "settings.json", study),
            "partitions": {}}
    for role in (PartitionRole.TRAINING, PartitionRole.VALIDATION):
        folder = tmp_path / role.value
        folder.mkdir()
        inputs = source_request[role.value.lower()]
        scopes, members = _scopes(manifest, study, role, "producer-" + role.value)
        ocr = adapter.read_ocr(inputs["ocr"], members)
        hashes = {i.source.receipt_id: i.approved_sha256 for i in ocr}
        pins = {"run_id": scopes[0].run_id, "ocr": inputs["ocr"], "ocr_hashes": _write(folder, "map.json", hashes)}
        packet = {"schema": "research03-public-extractor-predictions-v1", "methods": [],
                  "authority": ["generated"], "ocr_sha256_by_receipt": hashes,
                  "baseline_freeze_reference": study["baseline_freeze_reference"]}
        runtime = {"schema": "research03-public-extractor-execution-v1", "policy_state": "NATIVE_OUTPUT_ONLY",
                   "partition": role.value, "authorization_references": packet["authority"],
                   "baseline_freeze_reference": packet["baseline_freeze_reference"], "batches": []}
        for scope in scopes:
            name = scope.system_id
            batch_id = "bundle-" + adapter.digest(canonical_bytes(scope.identity_key))
            outputs, records = [], []
            for item in reversed(ocr):
                source = item.source
                key = source.receipt_id
                reason = None
                if source.processing_status.value == "OCR_FAILED":
                    reason = "OCR_FAILED"
                elif key.endswith("-003") and name in ("B2", "B3"):
                    reason = "METHOD_PRE_RESOLUTION_FAILURE"
                result = generated_record(item, reason)
                pred = result["prediction"]
                native = {"prediction": pred, "terminal_disposition": pred["execution_state"],
                          "pre_resolution_disposition": result["disposition"] if reason else None}
                if name == "B3" and reason is None:
                    enrich_b3(native, source)
                if key.endswith("-002"):
                    complete_receipt(native, source, name)
                outputs.append(native)
                records.append({"receipt_id": key, "reason": reason, "ocr_status": source.processing_status.value,
                                "method_error": {"type": "ValueError", "message": "fixture"} if reason and
                                reason != "OCR_FAILED" else None, "method_invoked": reason != "OCR_FAILED",
                                "terminal_disposition": pred["execution_state"], "ocr_sha256": item.approved_sha256})
            packet["methods"].append({"scope": asdict(scope), "bundle_id": batch_id, "outputs": outputs})
            runtime["batches"].append({"bundle_id": batch_id, "system_id": name, "receipts": records,
                                       "receipt_count": len(records), "terminal_counts": dict(Counter(
                                           r["terminal_disposition"] for r in records))})
        reseal(folder, pins, packet, runtime)
        bind["partitions"][role.value] = pins
    return bind, manifest, study, source_request


def test_pair_imports_deterministically_with_native_provenance(bound, tmp_path):
    binding, manifest, study, req = bound
    pin = _write(tmp_path, "binding.json", binding)
    results = [tmp_path/"out1", tmp_path/"out2"]
    for dest in results:
        adapter.adapt(pin, dest)
    counts = Counter()
    evidence = {}
    reconciled = {}
    for role in (PartitionRole.TRAINING, PartitionRole.VALIDATION):
        first, second = [p/role.value for p in results]
        evidence[role.value] = {}
        for path in first.iterdir():
            assert path.read_bytes() == (second/path.name).read_bytes()
            evidence[role.value][path.name] = pinned(path)["sha256"]
        pins = binding["partitions"][role.value]
        witness = read_json(pins["order_witness"])
        native = read_json(pins["predictions"])
        b2 = next(method for method in native["methods"] if method["scope"]["system_id"] == "B2")
        b2_by_receipt = {entry["prediction"]["runtime_receipt_id"]: entry["prediction"] for entry in b2["outputs"]}
        derived = json.loads((first/"baseline_predictions.json").read_bytes())
        provenance = json.loads((first/"derivation.json").read_bytes())
        assert provenance["original_pins"] == pins
        assert provenance["binding_sha256"] == pin["sha256"]
        assert provenance["derived_packet_sha256"] == evidence[role.value]["baseline_predictions.json"]
        counts.update(provenance["counts"])
        audit = iter(provenance["records"])
        for original, view in zip(native["methods"], derived["methods"], strict=True):
            assert (original["scope"], original["bundle_id"]) == (view["scope"], view["bundle_id"])
            for prior, out in zip(original["outputs"], view["outputs"], strict=True):
                log = next(audit)
                assert log["producer_output_sha256"] == adapter.digest(canonical_bytes(prior))
                assert out["prediction"] == prior["prediction"]
                assert out["prediction"]["execution_state"] == log["producer_terminal"] == prior["terminal_disposition"]
                assert log["producer_reason"] == prior["prediction"]["state_detail"]
                if prior["pre_resolution_disposition"] is None:
                    assert log["disposition_origin"] == log["decisions_origin"] == "EVALUATOR_DERIVED"
                    if prior["prediction"]["rows"]:
                        assert not out["completeness_issues"] and out["disposition"]["state"] == "AUTO_RESOLVED"
                        assert len(out["decisions"]) == 7
                    else:
                        assert "MINIMUM_EMITTED_ITEM_ROWS" in out["completeness_issues"]
                        assert out["disposition"]["state"] == "REVIEW_REQUIRED" and out["decisions"]
                else:
                    assert log["disposition_origin"] == "PRODUCER"
                    assert out["disposition"] == prior["pre_resolution_disposition"]
                    assert out["decisions"] == []
                if "b3_evidence" in prior:
                    assert log["original_b3_evidence"] == prior["b3_evidence"]
                    assert len(out["b3_provenance_by_field"]) == len(prior["b3_evidence"]["field_transformations"])
                    if prior["prediction"]["rows"]:
                        key = log["receipt_id"]
                        original_b2 = adapter.decode(adapter.PredictionReceipt, b2_by_receipt[key])
                        final_b3 = adapter.decode(adapter.PredictionReceipt, out["prediction"])
                        line_id = key + ":LINE_TOTAL"
                        store_id = key + ":STORE_NAME"
                        trace = out["b3_provenance_by_field"][line_id]
                        expected_original = "RM12.00" if role is PartitionRole.TRAINING else "12.00"
                        assert (trace["original_value"], trace["prediction"]) == (expected_original, "11.00")
                        assert trace["candidates"] == prior["b3_evidence"]["candidates"]
                        assert trace["diagnostics"] == prior["b3_evidence"]["diagnostics"]
                        assert [event["outcome"] for event in trace["events"]] == (
                            ["REPRESENTATION_CHANGED", "CANDIDATE_APPLIED"] if role is PartitionRole.TRAINING
                            else ["CANDIDATE_APPLIED"])
                        store = out["b3_provenance_by_field"][store_id]
                        assert [event["outcome"] for event in store["events"]] == ["REPRESENTATION_CHANGED"]
                        reconciled[role.value] = []
                        for changed in (trace, store):
                            field_id = changed["field_id"]
                            original_value = next(f.value for f in adapter.fields(original_b2) if f.runtime_field_id == field_id)
                            final_value = next(f.value for f in adapter.fields(final_b3) if f.runtime_field_id == field_id)
                            assert (changed["original_value"], changed["prediction"]) == (original_value, final_value)
                            assert changed["events"] == [event for event in prior["b3_evidence"]["rule_events"]
                                                         if field_id in event["target_field_ids"]]
                            reconciled[role.value].append({"field_id": field_id, "original_b2_value": original_value,
                                                          "final_b3_value": final_value, "events": changed["events"]})
        view_witness = json.loads((first/"baseline_predictions_order_witness.json").read_bytes())
        assert view_witness["bundles"] == witness["bundles"]
        assert view_witness["prediction_sha256"] != witness["prediction_sha256"]
        scopes, members = _scopes(manifest, study, role, pins["run_id"])
        payload = {"ocr": pins["ocr"], "predictions": pinned(first/"baseline_predictions.json"),
                   "order_witness": pinned(first/"baseline_predictions_order_witness.json"),
                   "b2_intermediates": req[role.value.lower()]["b2_intermediates"]}
        imported = import_partition(manifest, role, scopes, members, payload, binding["configuration_sha256"])
        assert len(imported.methods) == 3
    assert counts == {"STRUCTURED_OUTPUT": 332, "OCR_FAILED": 9, "METHOD_PRE_RESOLUTION_FAILURE": 4}
    assert reconciled.keys() == {"TRAINING", "VALIDATION"}
    _write(tmp_path, "generated-determinism.json", {"counts": counts, "equal_runs": 2, "hashes": evidence})
    _write(tmp_path, "b3-value-reconciliation.json", reconciled)


@pytest.mark.parametrize("fault", ["packet-hash", "witness-hash", "witness-order", "ocr-identity", "ocr-status",
                                  "configuration", "manifest", "missing-state", "missing-decision-source",
                                  "wrong-method", "wrong-partition", "wrong-receipt", "execution-order", "bad-terminal",
                                  "failure-reason", "b3-original", "b3-slice", "row-witness", "missing-b3", "extra-partition"])
def test_rejects_without_publishing(bound, tmp_path, fault):
    binding, _, _, _ = bound
    # Corrupt the second partition to cover atomic publication of a two-partition conversion.
    pins = binding["partitions"]["VALIDATION"]
    folder = tmp_path/"VALIDATION"
    packet, runtime, witness = [read_json(pins[k]) for k in ("predictions", "execution_record", "order_witness")]
    first = packet["methods"][0]["outputs"][0]
    if fault in ("packet-hash", "witness-hash"):
        pins["predictions" if fault == "packet-hash" else "order_witness"]["sha256"] = "0"*64
    elif fault == "configuration":
        binding["configuration_sha256"] = "0"*64
    elif fault == "manifest":
        binding["manifest_sha256"] = "0"*64
    elif fault == "extra-partition":
        binding["partitions"]["HELD_OUT_TEST"] = {"path": "FORBIDDEN"}
    else:
        if fault == "witness-order":
            witness["bundles"][0]["prediction_rows"].reverse()
        elif fault == "row-witness":
            row = next(r for r in witness["bundles"][0]["prediction_rows"] if r["rows"])
            row["rows"][0]["ordinal"] = 9
        elif fault == "ocr-identity":
            packet["ocr_sha256_by_receipt"][first["prediction"]["runtime_receipt_id"]] = "a"*64
        elif fault == "ocr-status":
            runtime["batches"][0]["receipts"][0]["ocr_status"] = "OCR_FAILED"
        elif fault == "wrong-method":
            packet["methods"][0]["scope"]["system_id"] = "B3"
        elif fault == "wrong-partition":
            packet["methods"][1]["scope"]["partition_id"] = "partition-training"
        elif fault == "wrong-receipt":
            first["prediction"]["runtime_receipt_id"] = "another-receipt"
        elif fault == "execution-order":
            runtime["batches"][1]["receipts"].reverse()
        elif fault == "missing-state":
            del first["terminal_disposition"]
        elif fault == "missing-decision-source":
            del first["pre_resolution_disposition"]
        elif fault == "bad-terminal":
            first["terminal_disposition"] = "UNKNOWN"
        elif fault == "failure-reason":
            packet["methods"][0]["outputs"][-1]["pre_resolution_disposition"]["failure_reason"] = "OTHER"
        elif fault == "b3-original":
            packet["methods"][2]["outputs"][0]["b3_evidence"]["field_transformations"][0]["original_field"]["field_id"] = "wrong"
        elif fault == "b3-slice":
            out = next(o for o in packet["methods"][2]["outputs"] if o["prediction"]["rows"])
            for record in [*out["b3_evidence"]["candidates"], *out["b3_evidence"]["rule_events"]]:
                record["source_slices"][0]["text"] = "other"
        elif fault == "missing-b3":
            del packet["methods"][2]["outputs"][0]["b3_evidence"]
        reseal(folder, pins, packet, runtime, witness if fault in ("witness-order", "row-witness") else None)
    with pytest.raises((ValueError, KeyError, TypeError)):
        adapter.adapt(_write(tmp_path, "binding.json", binding), tmp_path/"views")
    assert not (tmp_path/"views").exists()


@pytest.mark.parametrize(("fault", "expected"), [
    ("incorrect-original", "B3 event original value mismatch."),
    ("incorrect-result", "B3 event resulting value mismatch."),
    ("candidate-differs-from-final", "Applied B3 event differs from its candidate."),
    ("contradictory-representation", "Contradictory B3 value transformation."),
])
def test_b3_value_mismatch_rejects_without_publishing(bound, tmp_path, monkeypatch, fault, expected):
    binding, _, _, _ = bound
    originals = {Path(pin["path"]): Path(pin["path"]).read_bytes()
                 for partition in binding["partitions"].values() for name, pin in partition.items() if name != "run_id"}
    pins = binding["partitions"]["VALIDATION"]
    packet = read_json(pins["predictions"])
    runtime = read_json(pins["execution_record"])
    b3 = next(method for method in packet["methods"] if method["scope"]["system_id"] == "B3")
    evidence = next(o["b3_evidence"] for o in b3["outputs"] if o["prediction"]["rows"])
    applied = next(event for event in evidence["rule_events"] if event["outcome"] == "CANDIDATE_APPLIED")
    if fault == "incorrect-original":
        applied["original_values"] = ["13.00"]
    elif fault == "incorrect-result":
        applied["resulting_values"] = ["9.50"]
    elif fault == "candidate-differs-from-final":
        applied["candidate_values"] = applied["resulting_values"] = ["10.00"]
        evidence["candidates"][0]["value"] = "10.00"
    else:
        representation = next(event for event in evidence["rule_events"] if event["outcome"] == "REPRESENTATION_CHANGED")
        representation["resulting_values"] = representation["original_values"]

    invalid = tmp_path / "invalid-inputs"
    invalid.mkdir()
    reseal(invalid, pins, packet, runtime)
    pin = _write(invalid, "binding.json", binding)
    inputs = {**originals, **{path: path.read_bytes() for path in invalid.iterdir()}}
    entries = set(tmp_path.iterdir())
    writes = []
    write_artifact = adapter.write_artifact

    def record_staged_write(folder, name, value):
        write_artifact(folder, name, value)
        writes.append(folder / name)

    monkeypatch.setattr(adapter, "write_artifact", record_staged_write)
    destination = tmp_path / "views"
    with pytest.raises(ValueError) as caught:
        adapter.adapt(pin, destination)
    assert str(caught.value) == expected
    assert [path.parent.name for path in writes] == ["TRAINING"] * 3
    assert not destination.exists() and not any(path.exists() for path in writes)
    assert set(tmp_path.iterdir()) == entries
    assert all(path.read_bytes() == content for path, content in inputs.items())
    _write(tmp_path, "b3-negative-evidence.json", {"case": fault, "error_type": "ValueError", "error": expected,
           "staged_training_artifacts_removed": [path.name for path in writes], "destination_published": False,
           "unchanged_inputs": {str(path.relative_to(tmp_path)): adapter.digest(raw) for path, raw in inputs.items()}})

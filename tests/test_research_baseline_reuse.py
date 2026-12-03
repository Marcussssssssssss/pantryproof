"""Generated baseline import and cache verification. No empirical stage entry points."""
from dataclasses import asdict, replace
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from evaluation import research_baseline_reuse as reuse, research_execution_v1 as execution
from evaluation import research_runner_v0 as runner, research_workflow as workflow
from evaluation.manifest_schema import FittingExclusionEvidenceState, PartitionRole, ReceiptManifestEntry
from evaluation.prediction_schema import PredictionProvenance
from evaluation.research_files import digest, read_json
from evaluation.research_policy_v0 import _checked_examples
from pipeline.contracts import (FieldStatus, PolicyState, PreResolutionDisposition, ReceiptExtractionStatus,
                                ReceiptFieldName, ReceiptOutput, SourceEvidenceDecision, SourceProcessingStatus,
                                StructuredField)
from pipeline.layout_b2 import B2ExtractionResult, EXTRACTOR_VERSION
from test_evaluation_manifest import synthetic_manifest
from test_research_execution_v1 import COMPLETENESS
from test_research_workflow import _write, _source
from test_research_workstream_v0 import runner_inputs


SYSTEMS = ("B1", "B2", "B3")


def intermediate(source):
    def missing(name):
        return StructuredField("field-" + name.value, source.receipt_id, name, FieldStatus.MISSING,
                               unresolved_reason="generated omission")
    output = ReceiptOutput(source.receipt_id, missing(ReceiptFieldName.STORE_NAME),
                           missing(ReceiptFieldName.PURCHASE_DATE), (), missing(ReceiptFieldName.RECEIPT_TOTAL),
                           source, ReceiptExtractionStatus.FAILED, EXTRACTOR_VERSION)
    return B2ExtractionResult(output, None)


def generated_record(item, reason):
    source = item.source
    provenance = PredictionProvenance("fixture-event", item.approved_sha256, "generated-producer")
    if reason:
        output = runner._failed(source, provenance, reason)
    else:
        pred = reuse.adapt_b2_result_to_prediction_receipt(intermediate(source), provenance=provenance, row_ordinals=())
        output = runner.SystemOutput(pred, PreResolutionDisposition(PolicyState.REVIEW_REQUIRED, source.gate_result),
                                     COMPLETENESS.baseline_decisions(pred))
    record = asdict(output)
    del record["decision_evidence"]
    return record


@pytest.fixture
def corpus(tmp_path):
    m = synthetic_manifest()
    members = {r: tuple(f"{r.value.lower()}-{i:03}" for i in range(n))
               for r, n in ((PartitionRole.TRAINING, 86), (PartitionRole.VALIDATION, 29))}
    excluded = members[PartitionRole.TRAINING][:17]
    receipts = [ReceiptManifestEntry(key, "partition-" + role.value.lower(), "generated")
                for role, keys in members.items() for key in keys]
    receipts.append(m.receipts[-1])  # manifest metadata only
    groups = tuple(replace(g, group_id=g.kind.value + "-" + r.receipt_id, receipt_ids=(r.receipt_id,))
                   for r in receipts for g in (m.related_groups[0], m.related_groups[3]))
    m = replace(m, receipts=tuple(receipts), related_groups=groups,
                cohorts=(replace(m.cohorts[0], receipt_ids=tuple(r.receipt_id for r in receipts)), *m.cohorts[1:]),
                alignment_subset=replace(m.alignment_subset, receipt_ids=excluded),
                fitting_exclusion_evidence=replace(m.fitting_exclusion_evidence, excluded_receipt_ids=excluded,
                                                    state=FittingExclusionEvidenceState.INDEPENDENTLY_VERIFIED,
                                                    verification_reference="generated"))
    study = {"source_mode": "EMPIRICAL", "cohort_id": m.cohorts[0].cohort_id,
             "baseline_configurations": {s: "configuration-" + s for s in SYSTEMS},
             "software_identity": {"fixture": True}, "baseline_freeze_reference": "generated",
             "completeness": asdict(COMPLETENESS)}
    req = {"run_id": "generated-paired"}
    source = runner_inputs()[2][0].source
    for role, keys in members.items():
        label = role.value.lower()
        scopes, _ = workflow._scopes(m, study, role, "original-" + label)
        sources = {}
        pins = {}
        for i, key in enumerate(keys):
            s = _source(source, key).source
            if i == 0 or role is PartitionRole.TRAINING and i == 1:
                s = replace(s, processing_status=SourceProcessingStatus.OCR_FAILED, tokens=(),
                            gate_result=replace(s.gate_result, decision=SourceEvidenceDecision.INSUFFICIENT,
                                                reasons=("OCR_FAILED",)))
            item = runner.OcrInput(s, runner.source_digest(s))
            sources[key] = item
            pins[key] = None
        req[label] = {"ocr": _write(tmp_path, label + "-ocr.json", {k: asdict(v) for k, v in sources.items()}),
                      "baseline_batches": {}}
        # One genuine availability declaration in the generated fixture, all others explicitly unavailable.
        pins[keys[-1]] = _write(tmp_path, label + "-intermediate.json", asdict(intermediate(sources[keys[-1]].source)))
        req[label]["b2_intermediates"] = _write(tmp_path, label + "-availability.json", pins)
        for scope in scopes:
            rows = []
            for i, key in reversed(list(enumerate(keys))):
                reason = None
                if sources[key].source.processing_status is SourceProcessingStatus.OCR_FAILED:
                    reason = "OCR_FAILED"
                elif scope.system_id == "B1" and i in (3, 4):
                    reason = "METHOD_PRE_RESOLUTION_FAILURE"
                rows.append(generated_record(sources[key], reason))
            packet = {"schema": "research-predictions-v0", "manifest_sha256": reuse.manifest_digest(m),
                      "configuration_sha256": workflow._execution(study).sha256,
                      "ocr_sha256_by_receipt": {k: v.approved_sha256 for k, v in sources.items()},
                      "ocr_status_by_receipt": {k: v.source.processing_status.value for k, v in sources.items()},
                      "methods": [{"scope": asdict(scope), "bundle_id": "original-" + label + scope.system_id,
                                   "outputs": rows}]}
            frozen = runner.FrozenPredictions(runner.canonical_bytes(packet))
            fname = label + scope.system_id
            req[label]["baseline_batches"][scope.system_id] = {
                "predictions": _write(tmp_path, fname + ".json", frozen.payload),
                "order_witness": _write(tmp_path, fname + "-order.json", reuse.prediction_order_evidence(frozen))}
    return m, study, req


def test_six_batches_345_dispositions_and_shared_cache(corpus, tmp_path, monkeypatch):
    manifest, study, request = corpus
    def forbidden(*args, **kwargs):
        pytest.fail("Baseline or empirical stage dispatch during generated verification")
    for module, names in ((runner, ("_baseline", "extract_b1", "extract_b2", "apply_b3")),
                          (execution, ("extract_b2",)), (workflow, ("extract_b2", "fit_scorer", "fit_calibration"))):
        for name in names:
            monkeypatch.setattr(module, name, forbidden)
    reconstruct = Mock(side_effect=intermediate)
    monkeypatch.setattr(reuse, "extract_b2", reconstruct)
    training, valid = workflow._fit_imports(manifest, study, request, tmp_path)
    excluded = set(manifest.fitting_exclusion_evidence.excluded_receipt_ids)
    assert len(excluded) == 17 and excluded.isdisjoint(training.intermediates)
    assert {k for k,v in training.audit.items() if v["status"] == "FITTING_EXCLUDED"} == excluded
    details = []
    for batch in (training, valid):
        for system in SYSTEMS:
            original = read_json(batch.origins[system]["predictions"])["methods"][0]
            assert runner.canonical_bytes(batch.methods[system]) == runner.canonical_bytes(original)
            details.extend(o["prediction"]["state_detail"] for o in original["outputs"])
        for key, b2 in batch.intermediates.items():
            audit = batch.audit[key]
            assert audit["prediction_sha256"] == audit["accepted_prediction_sha256"]
            assert audit["intermediate_sha256"] == digest(runner.canonical_bytes(asdict(b2)))
            assert b2.receipt_output.source_evidence is next(i.source for i in batch.ocr if i.source.receipt_id == key)
    assert (len(details), details.count(None), details.count("OCR_FAILED"),
            details.count("METHOD_PRE_RESOLUTION_FAILURE")) == (345, 332, 9, 4)
    reconstructed = [c.args[0].receipt_id for c in reconstruct.call_args_list]
    assert len(reconstructed) == len(set(reconstructed)) == 95
    for batch in (training, valid):
        assert all(batch.audit[k]["operation"] == "REUSE" for k in batch.intermediates if k not in reconstructed)
    # Exercise the same label, candidate and resource call sites as fit with a controlled callback.
    seen = []
    def observe(b2, *args):
        seen.append(b2)
        return SimpleNamespace(correction=SimpleNamespace(fields=()))
    context = SimpleNamespace(run=observe, resources=SimpleNamespace(terminology=None), sha256="context")
    monkeypatch.setattr(execution, "check_alignment_selection", lambda *a: None)
    monkeypatch.setattr(execution, "aligned_field_pairs", lambda *a: ((), ()))
    monkeypatch.setattr(execution, "policy_candidate_evidence", lambda *a: {})
    from evaluation.research_comparison_v1 import _decode_output
    scope = reuse.decode(reuse.EvaluationRunScope, valid.methods["B2"]["scope"])
    receipts = tuple(SimpleNamespace(reference=SimpleNamespace(receipt_id=o["prediction"]["runtime_receipt_id"]),
                                     output=_decode_output(o), ocr_sha256=o["prediction"]["provenance"]["source_record_reference"])
                     for o in valid.methods["B2"]["outputs"])
    bound = SimpleNamespace(bundle=SimpleNamespace(scope=scope), partition_role=PartitionRole.VALIDATION,
                            manifest_sha256=reuse.manifest_digest(manifest), receipts=receipts,
                            frozen=SimpleNamespace(sha256="pred"), references_sha256="ref", join_sha256="join",
                            orders_sha256="orders")
    execution.label_candidates(manifest, bound, None, valid.ocr, alignment_sha256="align", rules=None,
                               context=context, approved_context_sha256=context.sha256, intermediates=valid.intermediates)
    expected_objects = {id(b) for b in valid.intermediates.values()}
    assert {id(b) for b in seen} == expected_objects
    seen.clear()
    scopes = tuple(reuse.decode(reuse.EvaluationRunScope, valid.methods[s]["scope"]) for s in SYSTEMS)
    def callback(source, b2, scope):
        seen.append(b2)
        return runner._failed(source, PredictionProvenance("generated", "generated", "mock"), "MOCK_OUTPUT")
    paired = runner.run_predictions(manifest, (*scopes, replace(scopes[0], system_id="PROPOSED")), valid.ocr,
                                    configuration_sha256="c"*64, baseline_disposition=forbidden,
                                    proposed=callback, imported=valid)
    assert {id(b) for b in seen} == expected_objects
    packet = json.loads(paired.payload)
    assert [m for m in packet["methods"] if m["scope"]["system_id"] != "PROPOSED"] == list(valid.methods.values())
    seen.clear()
    observations = workflow._resource_observations(context, valid.ocr, imported=valid)
    assert len(observations) == 29 and {id(b) for b in seen} == expected_objects
    assert reconstruct.call_count == len(reconstructed)
    _write(tmp_path, "generated-verification.json", {
        "source": "GENERATED_FIXTURE", "terminal_count": len(details),
        "structured": details.count(None), "ocr_failures": details.count("OCR_FAILED"),
        "method_failures": details.count("METHOD_PRE_RESOLUTION_FAILURE"),
        "baseline_dispatch_calls": 0, "bounded_reconstruction_calls": reconstruct.call_count,
        "reused_pinned_intermediates": sum(a.get("operation") == "REUSE"
                                          for batch in (training, valid) for a in batch.audit.values()),
        "alignment_exclusions": sorted(excluded), "validation_cache_objects_shared": len(expected_objects),
        "training_origins": training.origins, "validation_origins": valid.origins,
        "training_intermediates": training.audit, "validation_intermediates": valid.audit})


@pytest.mark.parametrize("fault", ["prediction-hash", "witness-hash", "witness-order", "missing-method",
                                  "unavailable-pin", "intermediate-hash", "exclusion", "wrong-role"])
def test_import_refuses_invalid_evidence(corpus, tmp_path, monkeypatch, fault):
    m, study, req = corpus
    batch = req["training"]["baseline_batches"]["B3"]
    if fault == "prediction-hash":
        batch["predictions"]["sha256"] = "0"*64
    elif fault == "witness-hash":
        batch["order_witness"]["sha256"] = "0"*64
    elif fault == "witness-order":
        witness = read_json(batch["order_witness"])
        witness["bundles"][0]["prediction_rows"].reverse()
        batch["order_witness"] = _write(tmp_path, "wrong-order.json", witness)
    elif fault == "missing-method":
        del req["validation"]["baseline_batches"]["B1"]
    elif fault == "exclusion":
        m = replace(m, alignment_subset=replace(m.alignment_subset, receipt_ids=m.alignment_subset.receipt_ids[:-1]),
                    fitting_exclusion_evidence=replace(m.fitting_exclusion_evidence,
                    excluded_receipt_ids=m.fitting_exclusion_evidence.excluded_receipt_ids[:-1]))
    elif fault == "wrong-role":
        req["training"]["baseline_batches"] = req["validation"]["baseline_batches"]
    else:
        inventory = read_json(req["training"]["b2_intermediates"])
        if fault == "unavailable-pin":
            del inventory["training-085"]
        else:
            inventory["training-085"]["sha256"] = "0"*64
        req["training"]["b2_intermediates"] = _write(tmp_path, "invalid-inventory.json", inventory)
    monkeypatch.setattr(reuse, "extract_b2", lambda *_: pytest.fail("unexpected reconstruction"))
    with pytest.raises(ValueError):
        workflow._fit_imports(m, study, req, tmp_path)


def test_parity_failure_is_terminal_and_records_both(corpus, tmp_path, monkeypatch):
    m, study, req = corpus
    def wrong(source):
        result = intermediate(source)
        return replace(result, receipt_output=replace(result.receipt_output,
                                                       extraction_status=ReceiptExtractionStatus.PARTIAL))
    reconstruct = Mock(side_effect=wrong)
    monkeypatch.setattr(reuse, "extract_b2", reconstruct)
    with pytest.raises(ValueError, match="parity mismatch"):
        workflow._fit_imports(m, study, req, tmp_path)
    evidence = json.loads((tmp_path / "b2-parity-mismatch.json").read_bytes())
    assert evidence["accepted"]["extraction_status"] == "FAILED"
    assert evidence["observed"]["extraction_status"] == "PARTIAL"
    assert evidence["audit"]["prediction_sha256"] != evidence["audit"]["accepted_prediction_sha256"]
    reconstruct.assert_called_once()


def test_held_out_blocked_before_reads_and_partition_guards(corpus, monkeypatch):
    m, _, _ = corpus
    monkeypatch.setattr(reuse, "read_ocr", lambda *_: pytest.fail("held-out read"))
    with pytest.raises(ValueError, match="development"):
        reuse.import_partition(m, PartitionRole.HELD_OUT_TEST, (), set(), {}, "0"*64)
    for role, key in ((PartitionRole.TRAINING, "training-000"), (PartitionRole.TRAINING, "validation-001"),
                      (PartitionRole.VALIDATION, "training-025"), (PartitionRole.VALIDATION, "receipt-held-out")):
        sample = SimpleNamespace(receipt_id=key, field_id="field", correct=True,
                                 candidate=SimpleNamespace(candidate_id="c", admitted=True))
        with pytest.raises(ValueError, match="designated partition"):
            _checked_examples(m, (sample,), role)


def test_native_three_method_partition_export(corpus, tmp_path):
    manifest, study, req = corpus
    data = dict(req["validation"])
    batches = data.pop("baseline_batches")
    packets = [read_json(batches[s]["predictions"]) for s in SYSTEMS]
    native = {**packets[0], "methods": [packet["methods"][0] for packet in packets]}
    frozen = runner.FrozenPredictions(runner.canonical_bytes(native))
    data["predictions"] = _write(tmp_path, "native.json", frozen.payload)
    data["order_witness"] = _write(tmp_path, "native-witness.json", reuse.prediction_order_evidence(frozen))
    scopes, eligible = workflow._scopes(manifest, study, PartitionRole.VALIDATION, "paired")
    imported = reuse.import_partition(manifest, PartitionRole.VALIDATION, scopes, eligible, data,
                                      workflow._execution(study).sha256)
    assert list(imported.methods.values()) == native["methods"]
    assert all(origin["predictions"] == data["predictions"] for origin in imported.origins.values())


def test_paired_b3_preserves_original_trace_binding():
    from test_research_execution_v1 import bind, reference
    from evaluation.research_comparison_v1 import _decode_output

    manifest, scopes, items = runner_inputs()
    scope = scopes[2]
    item, = items
    original_configuration = "a" * 64
    paired_configuration = "b" * 64
    output = _decode_output(generated_record(item, None))
    traces = tuple(runner.canonical_bytes({
        "field_id": d.field_id, "source": item.approved_sha256,
        "original_value": d.original_value, "prediction": d.prediction}).decode() for d in output.decisions)
    decisions = tuple(replace(d, decision_evidence_sha256=digest(t.encode()))
                      for d, t in zip(output.decisions, traces, strict=True))
    record = runner._frozen_output(replace(output, decisions=decisions, decision_evidence=traces),
                                   scope, original_configuration)
    method = {"scope": asdict(scope), "bundle_id": "generated-b3", "outputs": [record]}
    packet = {"schema": "research-predictions-v0", "methods": [method],
              "manifest_sha256": reuse.manifest_digest(manifest), "configuration_sha256": paired_configuration,
              "ocr_sha256_by_receipt": {item.source.receipt_id: item.approved_sha256},
              "baseline_origins": {"B3": {"configuration_sha256": original_configuration,
                                          "method_sha256": digest(runner.canonical_bytes(method))}}}
    frozen = runner.FrozenPredictions(runner.canonical_bytes(packet))
    refs = (reference(item.source.receipt_id),)
    result = bind(manifest, scope, frozen, refs, baseline_trace_configuration=original_configuration)
    assert result.receipts[0].output.decision_evidence == tuple(
        runner.canonical_bytes(record["b3_provenance_by_field"][d.field_id]).decode() for d in decisions)
    assert result.bundle.provenance.source_record_reference == paired_configuration
    with pytest.raises(ValueError, match="trace configuration"):
        bind(manifest, scope, frozen, refs, baseline_trace_configuration=paired_configuration)


def test_installed_b2_once_against_generated_blank_layout_golden(tmp_path, monkeypatch):
    source = runner_inputs()[2][0].source
    source = replace(source, tokens=(replace(source.tokens[0], original_text=" "),))
    key = source.receipt_id
    item = runner.OcrInput(source, runner.source_digest(source))
    record = json.loads(runner.canonical_bytes(generated_record(item, None)))
    reasons = ("No safe alphabetic heading was observed in the header zone.",
               "No supported purchase-date evidence was observed in the date zone.",
               "No explicit TOTAL or GRAND TOTAL anchor was observed.")
    for field, decision, suffix, reason in zip(record["prediction"]["receipt_fields"], record["decisions"],
                                                ("store-name", "purchase-date", "receipt-total"), reasons, strict=True):
        field["runtime_field_id"] = decision["field_id"] = f"{key}:b2:{suffix}"
        field["unresolved_reason"] = reason
    pin = _write(tmp_path, "generated-b2-record.json", record)
    batch = reuse.ImportedBaselines({"B2": {"outputs": [record]}}, {"B2": {"predictions": pin}},
                                    (item,), {}, {key: None}, {}, {})
    counted = Mock(wraps=reuse.extract_b2)
    monkeypatch.setattr(reuse, "extract_b2", counted)
    reuse.prepare_intermediates(batch, set(), tmp_path)
    counted.assert_called_once_with(source)
    assert batch.audit[key]["status"] == "PARITY_VERIFIED"
    assert batch.intermediates[key].receipt_output.source_evidence is source
    _write(tmp_path, "generated-installed-b2-parity.json", batch.audit)

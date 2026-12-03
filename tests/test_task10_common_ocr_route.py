"""Task10 regression coverage using generated images and recorded synthetic OCR."""

from dataclasses import asdict, replace
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from unittest.mock import Mock

from PIL import Image
import pytest

from evaluation import research_execution_v1 as execution, research_files, research_runner_v0 as runner
from evaluation.manifest_schema import ReceiptManifestEntry, RelatedGroupKind, RelatedRecordGroup
from evaluation.research_files import read_ocr, write_artifact
from pipeline import native_local_image_provider_v0, ocr_adapter
from pipeline.contracts import ReceiptFieldName, SourceProcessingStatus
from pipeline.proposed.receipt_correction_v1 import ReceiptMethodConfig
from pipeline.proposed.receipt_resources_v1 import ReceiptResources
from scripts import research_ocr as export
from test_receipt_research_v1 import verification
from test_research_workstream_v0 import runner_inputs


PROFILE = "task10-synthetic-processing-profile"
GATE_POLICY = "task10-synthetic-gate-policy"
RECEIPT = "task10-synthetic-receipt"
OTHER_RECEIPT = "task10-synthetic-other"


def sha(raw):
    return sha256(raw).hexdigest()


def observation(receipt_id, payload):
    original, png = BytesIO(), BytesIO()
    color = tuple(sha256(receipt_id.encode()).digest()[:3])
    with Image.new("RGB", (320, 160), color) as image:
        image.save(original, format="JPEG")
        image.save(png, format="PNG")
        raster_sha256 = sha(image.tobytes("raw", "BGR"))
    roster = {"original_sha256": sha(original.getvalue()), "png_sha256": sha(png.getvalue())}
    capture = dict(
        roster, receipt_id=receipt_id, image_id=f"image-{receipt_id}", status="COMPLETED",
        bgr8_sha256=raster_sha256, width=320, height=160, session_sha256=sha(b"synthetic session"),
        processing_profile_reference=PROFILE, payload=payload,
    )
    gate = dict(receipt_id=receipt_id, gate_result_id=f"gate-{receipt_id}", decision="SUFFICIENT", reasons=[])
    return roster, capture, gate


@pytest.fixture
def sample():
    return observation(RECEIPT, {
        "rec_texts": [" TEST MART ", "DATE:"], "rec_scores": [0.75, None],
        "rec_polys": [[[0, 0], [40, 0], [40, 10], [0, 10]], [[0, 20], [20, 20], [20, 30], [0, 30]]],
    })


def seal(folder, capture, gate, **gate_overrides):
    receipt_id = capture["receipt_id"]
    capture_pin = write_artifact(folder, f"{receipt_id}-capture.json", capture)
    envelope = dict(capture_sha256=capture_pin["sha256"], gate_policy_reference=GATE_POLICY, result=gate)
    envelope.update(gate_overrides)
    gate_pin = write_artifact(folder, f"{receipt_id}-gate.json", envelope)
    return {"capture": capture_pin, "gate": gate_pin}


def request(folder, entries):
    return dict(captures_and_gates=write_artifact(folder, "entries.json", entries),
                gate_policy_reference=GATE_POLICY, processing_profile_reference=PROFILE)


def output_folder(folder):
    out = folder / "assembly"
    out.mkdir()
    return out


@pytest.mark.parametrize("kind", ["recognized", "completed-empty", "failed"])
def test_exact_capture_gate_and_source_identities(tmp_path, sample, kind):
    image, capture, gate = sample
    if kind != "recognized":
        gate.update(decision="INSUFFICIENT", reasons=[kind])
        capture["payload"] = {"rec_texts": [], "rec_scores": [], "rec_polys": []}
    if kind == "failed":
        capture.update(status="FAILED", payload=None)
    pins = seal(tmp_path, capture, gate)
    capture_raw = Path(pins["capture"]["path"]).read_bytes()
    gate_raw = Path(pins["gate"]["path"]).read_bytes()
    assert sha(capture_raw) == pins["capture"]["sha256"] == json.loads(gate_raw)["capture_sha256"]
    assert sha(gate_raw) == pins["gate"]["sha256"]
    assert json.loads(gate_raw)["gate_policy_reference"] == GATE_POLICY

    roster = {RECEIPT: image}
    out = output_folder(tmp_path)
    pin = export.assemble(request(tmp_path, {RECEIPT: pins}), roster, out)
    loaded, = read_ocr(pin, roster)
    source = loaded.source
    assert source.receipt_id == gate["receipt_id"] == capture["receipt_id"] == RECEIPT
    assert source.image_id == capture["image_id"]
    assert source.provenance.content_sha256 == source.provenance.source_reference == image["png_sha256"]
    assert capture["original_sha256"] == image["original_sha256"] != image["png_sha256"]
    assert source.provenance.source_system == capture["processing_profile_reference"] == PROFILE
    assert json.loads(runner.canonical_bytes(asdict(source.gate_result))) == gate
    assert source.processing_status is (
        SourceProcessingStatus.OCR_FAILED if kind == "failed" else SourceProcessingStatus.OCR_COMPLETED
    )
    if kind == "recognized":
        assert [token.original_text for token in source.tokens] == capture["payload"]["rec_texts"]
        assert [token.raw_confidence for token in source.tokens] == capture["payload"]["rec_scores"]
        assert [[[p.x, p.y] for p in token.polygon] for token in source.tokens] == capture["payload"]["rec_polys"]
    else:
        assert source.tokens == ()

    ocr_raw = (out / "ocr.json").read_bytes()
    record = json.loads(ocr_raw)[RECEIPT]
    digest = sha(runner.canonical_bytes(record["source"]))
    assert sha(ocr_raw) == pin["sha256"]
    assert record["approved_sha256"] == loaded.approved_sha256 == runner.source_digest(source) == digest
    assert (out / "ocr_hashes.json").read_bytes() == runner.canonical_bytes({RECEIPT: digest})
    assert Path(pins["capture"]["path"]).read_bytes() == capture_raw
    assert Path(pins["gate"]["path"]).read_bytes() == gate_raw


@pytest.mark.parametrize("case", ["modified-capture-bytes", "incorrect-capture-digest", "modified-gate-bytes"])
def test_exact_input_bytes_are_required(tmp_path, sample, case):
    image, capture, gate = sample
    pins = seal(tmp_path, capture, gate)
    if case == "incorrect-capture-digest":
        pins["capture"]["sha256"] = "0" * 64
    else:
        changed = pins["capture" if case == "modified-capture-bytes" else "gate"]
        path = Path(changed["path"])
        path.write_bytes(path.read_bytes() + b"\n")  # Same JSON, different exact bytes.
    out = output_folder(tmp_path)
    with pytest.raises(ValueError, match="Pinned input SHA-256 differs"):
        export.assemble(request(tmp_path, {RECEIPT: pins}), {RECEIPT: image}, out)
    assert list(out.iterdir()) == []


@pytest.mark.parametrize(("change", "message"), [
    ("gate-capture-digest", "Gate did not bind"),
    ("gate-policy", "Gate did not bind"),
    ("capture-receipt", "Capture identity mismatch"),
    ("gate-receipt", "Gate result receipt_id"),
    ("original-digest", "Capture identity mismatch"),
    ("png-digest", "Capture identity mismatch"),
    ("profile", "Capture identity mismatch"),
    ("missing-receipt", "Gate/receipt roster mismatch"),
    ("extra-receipt", "Gate/receipt roster mismatch"),
    ("unavailable", "Unavailable runtime"),
    ("invalid-status", "Unavailable runtime"),
    ("failed-with-payload", "Failed capture requires recorded insufficiency"),
    ("failed-with-sufficient-gate", "Failed capture requires recorded insufficiency"),
    ("malformed-payload", "rec_scores"),
])
def test_assembly_rejects_inconsistent_records_without_publication(tmp_path, sample, change, message):
    image, capture, gate = sample
    image2, capture2, gate2 = observation(OTHER_RECEIPT, capture["payload"])
    entries = {OTHER_RECEIPT: seal(tmp_path, capture2, gate2)}
    roster = {OTHER_RECEIPT: image2, RECEIPT: image}
    capture.update({
        "capture-receipt": {"receipt_id": "another-receipt"},
        "original-digest": {"original_sha256": image2["original_sha256"]},
        "png-digest": {"png_sha256": image2["png_sha256"]},
        "profile": {"processing_profile_reference": "another-profile"},
        "unavailable": {"status": "UNAVAILABLE", "payload": None},
        "invalid-status": {"status": "OCR_COMPLETED"},
        "failed-with-payload": {"status": "FAILED"},
        "failed-with-sufficient-gate": {"status": "FAILED", "payload": None},
        "malformed-payload": {"payload": {"rec_texts": ["X"], "rec_scores": [], "rec_polys": []}},
    }.get(change, {}))
    if change == "gate-receipt":
        gate["receipt_id"] = OTHER_RECEIPT
    if change == "failed-with-payload":
        gate.update(decision="INSUFFICIENT", reasons=["failure"])
    overrides = {
        "gate-capture-digest": {"capture_sha256": entries[OTHER_RECEIPT]["capture"]["sha256"]},
        "gate-policy": {"gate_policy_reference": "another-policy"},
    }.get(change, {})
    if change != "missing-receipt":
        entries[RECEIPT] = seal(tmp_path, capture, gate, **overrides)
    if change == "extra-receipt":
        del roster[OTHER_RECEIPT]

    out = output_folder(tmp_path)
    with pytest.raises(ValueError, match=message):
        export.assemble(request(tmp_path, entries), roster, out)
    assert list(out.iterdir()) == []


def test_read_ocr_rejects_changed_source_even_with_fresh_file_pin(tmp_path, sample):
    image, capture, gate = sample
    roster = {RECEIPT: image}
    pin = export.assemble(request(tmp_path, {RECEIPT: seal(tmp_path, capture, gate)}), roster, output_folder(tmp_path))
    records = json.loads(Path(pin["path"]).read_bytes())
    records[RECEIPT]["source"]["tokens"][0]["original_text"] = "changed"
    tampered = write_artifact(tmp_path, "tampered-ocr.json", records)
    with pytest.raises(ValueError, match="source package does not match its OCR identity"):
        read_ocr(tampered, roster)


def test_assembled_ocr_is_shared_by_the_four_real_methods(tmp_path, monkeypatch):
    manifest, scopes, (fixture_input,) = runner_inputs()
    first = fixture_input.source.receipt_id
    second = OTHER_RECEIPT
    manifest = replace(
        manifest,
        receipts=(*manifest.receipts, ReceiptManifestEntry(second, scopes[0].partition_id, "synthetic")),
        related_groups=(*manifest.related_groups, *(
            RelatedRecordGroup(f"{kind.value}-{second}", kind, (second,), "synthetic")
            for kind in (RelatedGroupKind.CONTRIBUTOR, RelatedGroupKind.TRANSACTION)
        )),
        cohorts=tuple(replace(c, receipt_ids=(*c.receipt_ids, second)) if c.cohort_id == scopes[0].cohort_id else c
                      for c in manifest.cohorts),
    )
    tokens = fixture_input.source.tokens
    payload = {
        "rec_texts": [t.original_text for t in tokens], "rec_scores": [None] * len(tokens),
        "rec_polys": [[[p.x, p.y] for p in t.polygon] for t in tokens],
    }
    roster = {}
    entries = {}
    for receipt_id in (first, second):
        image, capture, gate = observation(receipt_id, payload)
        roster[receipt_id] = image
        entries[receipt_id] = seal(tmp_path, capture, gate)
    out = output_folder(tmp_path)
    loaded = read_ocr(export.assemble(request(tmp_path, entries), roster, out), roster)
    by_id = {item.source.receipt_id: item for item in loaded}
    hashes = json.loads((out / "ocr_hashes.json").read_bytes())
    assert len(set(hashes.values())) == 2
    assert hashes == {key: item.approved_sha256 for key, item in by_id.items()}
    assert all(t.raw_confidence is None for item in loaded for t in item.source.tokens)

    def forbid(*args, **kwargs):
        pytest.fail("Prediction attempted to access OCR production, preprocessing, or reference labels")

    for module, name in ((export, "capture"), (export, "adapt_paddleocr_result"),
                         (ocr_adapter, "adapt_paddleocr_result"), (native_local_image_provider_v0, "_prepare_frame"),
                         (research_files, "read_references"), (research_files, "finalized_reference")):
        monkeypatch.setattr(module, name, forbid)
    spies = [(module, name, Mock(wraps=getattr(module, name))) for module, name in (
        (execution, "run_predictions"), (runner, "_run_method"), (runner, "extract_b1"),
        (runner, "extract_b2"), (runner, "apply_b3"), (execution, "run_proposed_receipt_v1"),
    )]
    for module, name, spy in spies:
        monkeypatch.setattr(module, name, spy)
    run, dispatch, b1, b2, b3, proposed = (spy for _, _, spy in spies)

    policy_fixture = verification()
    scorer = replace(policy_fixture.scorer, membership_sha256=execution.manifest_digest(manifest))
    calibration = replace(policy_fixture.calibration, scorer_sha256=scorer.sha256)
    fields = tuple(ReceiptFieldName)
    policies = tuple(execution.FieldPolicy(name, execution.VerificationPolicy(0.5, False), 0.0) for name in fields)
    config = execution.ResearchExecution(
        execution.CommonCompleteness("synthetic-v1", "synthetic-completeness", 1, fields), "synthetic-baselines",
        execution.CandidateContext(ReceiptResources(), ReceiptMethodConfig(), "synthetic-resource"),
        scorer, calibration, (execution.ProposedPolicy(scopes[-1].configuration_id, policies),),
    )
    stale = (replace(loaded[0], approved_sha256="0" * 64), *loaded[1:])
    with pytest.raises(ValueError, match="differs from its approved identity"):
        config.run(manifest, scopes, stale, approved_sha256=config.sha256)
    assert not dispatch.called

    packet = json.loads(config.run(manifest, scopes, loaded, approved_sha256=config.sha256).payload)
    assert run.call_args.args[2] is loaded
    assert packet["ocr_sha256_by_receipt"] == hashes
    systems = {"B1", "B2", "B3", "PROPOSED"}
    assert {(c.args[0].system_id, c.args[1].receipt_id) for c in dispatch.call_args_list} == {
        (system, key) for system in systems for key in by_id
    }
    for call in dispatch.call_args_list:
        _, source, provenance, *_ = call.args
        assert source is by_id[source.receipt_id].source
        assert provenance.source_record_reference == hashes[source.receipt_id]
    assert dispatch.call_count == 4 * len(by_id)
    for spy, repetitions in ((b1, 1), (b2, 3), (b3, 1), (proposed, 1)):
        seen = [c.args[0] if spy in (b1, b2) else c.args[0].receipt_output.source_evidence
                for c in spy.call_args_list]
        assert len(seen) == repetitions * len(by_id)
        for item in by_id.values():
            assert sum(source is item.source for source in seen) == repetitions

    assert {m["scope"]["system_id"] for m in packet["methods"]} == systems
    for method in packet["methods"]:
        assert len(method["outputs"]) == len(by_id)
        for output in method["outputs"]:
            prediction = output["prediction"]
            key = prediction["runtime_receipt_id"]
            assert prediction["structured_output_present"] and prediction["rows"]
            assert prediction["provenance"]["source_record_reference"] == hashes[key]
            assert json.loads(runner.canonical_bytes(asdict(by_id[key].source.gate_result))) == output["disposition"]["gate_result"]
            for row in prediction["rows"]:
                actual_fields = prediction["receipt_fields"] + row["fields"]
                assert len(actual_fields) == 7 and {f["field_name"] for f in actual_fields} == {f.value for f in fields}
                assert all(by_id[key].source.token_ids.issuperset(f["source_token_ids"]) for f in actual_fields)
            if method["scope"]["system_id"] != "PROPOSED":
                assert all(d["correctness_probability"] is None for d in output["decisions"])


def test_failed_capture_never_enters_recognition_adapter(sample, monkeypatch):
    image, capture, gate = sample
    capture.update(status="FAILED", payload=None)
    gate.update(decision="INSUFFICIENT", reasons=["recorded gate reason"])
    adapter = Mock(side_effect=AssertionError("failed observation cannot be decoded as a completion"))
    monkeypatch.setattr(export, "adapt_paddleocr_result", adapter)
    result = export.package(RECEIPT, image, capture, gate, PROFILE)
    assert result["source"]["processing_status"] is SourceProcessingStatus.OCR_FAILED
    assert not result["source"]["tokens"]
    assert result["source"]["gate_result"]["reasons"] == tuple(gate["reasons"])
    adapter.assert_not_called()


def test_matching_malformed_source_digests_do_not_establish_identity(sample):
    image, capture, gate = sample
    for name in ("png_sha256", "original_sha256"):
        with pytest.raises(ValueError, match="Capture identity mismatch"):
            export.package(RECEIPT, dict(image, **{name: "invalid"}), dict(capture, **{name: "invalid"}),
                           gate, PROFILE)


def test_r01e_in_memory_baseline_dispatch_and_seven_field_contract(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Baseline dispatch crossed an OCR, reference, publication or Proposed boundary")

    for module, name in (
        (export, "capture"), (export, "assemble"), (export, "adapt_paddleocr_result"),
        (ocr_adapter, "adapt_paddleocr_result"), (native_local_image_provider_v0, "_prepare_frame"),
        (research_files, "read_references"), (research_files, "finalized_reference"),
        (export, "write_artifact"), (research_files, "write_artifact"), (runner.FrozenPredictions, "write_new"),
        (execution, "run_proposed_receipt_v1"),
    ):
        monkeypatch.setattr(module, name, forbidden)

    manifest, scopes, (first_input,) = runner_inputs()
    first = first_input.source
    second = replace(
        first, receipt_id=OTHER_RECEIPT, image_id="synthetic-other-image",
        provenance=replace(first.provenance, source_reference="memory://synthetic-other-image"),
        gate_result=replace(first.gate_result, receipt_id=OTHER_RECEIPT, gate_result_id="synthetic-other-gate"),
        tokens=tuple(replace(t, receipt_id=OTHER_RECEIPT, token_id=f"other-{t.token_id}")
                     for t in first.tokens if t.token_id not in {"date-label", "date-value"}),
    )
    sources = {s.receipt_id: s for s in (first, second)}
    assert len(sources) == 2 and first.token_ids.isdisjoint(second.token_ids)
    assert first.gate_result.gate_result_id != second.gate_result.gate_result_id
    manifest = replace(
        manifest, receipts=(*manifest.receipts, ReceiptManifestEntry(OTHER_RECEIPT, scopes[0].partition_id, "synthetic")),
        related_groups=(*manifest.related_groups, *(
            RelatedRecordGroup(f"{kind.value}-{OTHER_RECEIPT}", kind, (OTHER_RECEIPT,), "synthetic")
            for kind in (RelatedGroupKind.CONTRIBUTOR, RelatedGroupKind.TRANSACTION)
        )),
        cohorts=tuple(replace(c, receipt_ids=(*c.receipt_ids, OTHER_RECEIPT)) if c.cohort_id == scopes[0].cohort_id
                      else c for c in manifest.cohorts),
    )
    snapshots = {key: runner.canonical_bytes(asdict(s)) for key, s in sources.items()}
    hashes = {key: sha(raw) for key, raw in snapshots.items()}
    assert len(set(hashes.values())) == 2 and hashes[first.receipt_id] == first_input.approved_sha256
    inputs = (first_input, runner.OcrInput(second, hashes[OTHER_RECEIPT]))
    config = execution.ResearchExecution(
        execution.CommonCompleteness("synthetic-v1", "synthetic-completeness", 1, tuple(ReceiptFieldName)),
        "synthetic-baselines",
    )
    spies = {}
    for name in ("_run_method", "extract_b1", "extract_b2", "apply_b3"):
        spies[name] = Mock(wraps=getattr(runner, name))
        monkeypatch.setattr(runner, name, spies[name])

    stale = (first_input, replace(inputs[1], approved_sha256=first_input.approved_sha256))
    with pytest.raises(ValueError, match="differs from its approved identity"):
        config.run(manifest, scopes[:3], stale, approved_sha256=config.sha256)
    for spy in spies.values():
        spy.assert_not_called()

    packet = json.loads(config.run(manifest, scopes[:3], inputs, approved_sha256=config.sha256).payload)
    assert packet["ocr_sha256_by_receipt"] == hashes
    systems = ["B1", "B2", "B3"]
    expected_dispatch = [(system, key) for system in systems for key in sorted(sources)]
    dispatch = spies["_run_method"].call_args_list
    assert [(c.args[0].system_id, c.args[1].receipt_id) for c in dispatch] == expected_dispatch
    for call in dispatch:
        _, source, provenance, _, proposed = call.args
        assert proposed is None and source is sources[source.receipt_id]
        assert provenance.source_record_reference == hashes[source.receipt_id]
    for name, count in (("extract_b1", 1), ("extract_b2", 2), ("apply_b3", 1)):
        seen = [c.args[0] for c in spies[name].call_args_list]
        if name == "apply_b3":
            seen = [b2.receipt_output.source_evidence for b2 in seen]
        assert len(seen) == count * len(sources)
        for source in sources.values():
            assert sum(s is source for s in seen) == count
            assert runner.canonical_bytes(asdict(source)) == snapshots[source.receipt_id]

    receipt_roles = ["STORE_NAME", "PURCHASE_DATE", "RECEIPT_TOTAL"]
    row_roles = ["ITEM_DESCRIPTION", "QUANTITY", "UNIT_PRICE", "LINE_TOTAL"]
    assert [method["scope"]["system_id"] for method in packet["methods"]] == systems
    for method in packet["methods"]:
        system = method["scope"]["system_id"]
        outputs = method["outputs"]
        assert [o["prediction"]["runtime_receipt_id"] for o in outputs] == sorted(sources)
        for output in outputs:
            pred = output["prediction"]
            key = pred["runtime_receipt_id"]
            source = sources[key]
            assert pred["provenance"]["source_record_reference"] == hashes[key]
            assert output["disposition"]["gate_result"] == json.loads(snapshots[key])["gate_result"]
            rows = pred["rows"]
            assert pred["structured_output_present"] and len(rows) == 2
            prefix = f"{key}:b1" if system == "B1" else f"{key}:b2"
            groups = [(None, receipt_roles, pred["receipt_fields"])]
            for i, row in enumerate(rows):
                row_id = f"{prefix}:item-{i + 1}" if system == "B1" else f"{prefix}:row:{i:06d}"
                assert (row["runtime_receipt_id"], row["runtime_row_id"], row["output_ordinal"]) == (key, row_id, i)
                groups.append((row_id, row_roles, row["fields"]))
            field_ids = []
            for row_id, roles, fields in groups:
                assert [f["field_name"] for f in fields] == roles
                for role, field in zip(roles, fields, strict=True):
                    field_id = f"{row_id or prefix}:{role.lower().replace('_', '-')}"
                    assert (field["runtime_field_id"], field["runtime_receipt_id"], field["item_row_id"]) == (
                        field_id, key, row_id)
                    field_ids.append(field_id)
                    assert source.token_ids.issuperset(field["source_token_ids"])
                    if field["status"] == "EXTRACTED":
                        assert field["value"] is not None and field["source_token_ids"]
                    else:
                        assert field["status"] in ("MISSING", "UNRESOLVED")
                        assert field["value"] is None and field["unresolved_reason"]
            date = pred["receipt_fields"][1]
            if source is second:
                assert date["status"] in ("MISSING", "UNRESOLVED") and date["value"] is None
            assert len(set(field_ids)) == len(field_ids) == 3 + 4 * len(rows)
            assert [d["field_id"] for d in output["decisions"]] == field_ids
            assert all(d["correctness_probability"] is None for d in output["decisions"])


def test_r01d_rejects_identity_mismatches_before_dispatch(monkeypatch):
    from evaluation import research_workflow as workflow
    from test_research_execution_v1 import r01d_inputs

    dispatch = Mock(side_effect=AssertionError("Rejected study reached method dispatch"))
    monkeypatch.setattr(runner, "_run_method", dispatch)
    entry = Mock(side_effect=AssertionError("Rejected study reached scope construction"))
    monkeypatch.setattr(workflow, "_scopes", entry)
    cases = [
        *((f"source-{name}", f"{name} implementation identity mismatch") for name in ("B1", "B2", "B3")),
        *((f"manifest-{name}", f"{name} manifest identity mismatch") for name in ("B1", "B2", "B3")),
        ("self-value", "B2 manifest identity mismatch"),
        ("external-pin", "B1 manifest identity mismatch"),
        ("upstream-implementation_sha256", "B3 upstream B2 implementation_sha256 mismatch"),
        ("upstream-manifest_sha256", "B3 upstream B2 manifest_sha256 mismatch"),
        ("contract", "Shared contract identity mismatch"), ("runtime", "Python runtime identity mismatch"),
        ("specification", "Runtime specification identity mismatch"), ("package", "Dependency identity mismatch"),
        ("study-bytes", "Pinned input SHA-256 differs"), ("study-object", "Study configuration identity mismatch"),
        ("matcher", "Matcher Unicode runtime identity mismatch"),
    ]
    for case, message in cases:
        with monkeypatch.context() as patch:
            study, pin, files, paths, expected = r01d_inputs(patch)
            request = pin()
            changed = sha(b"one generated mismatch")
            if case.startswith("source-"):
                files[paths[case[-2:]][0]] += b"# changed source\n"
            elif case.startswith("manifest-"):
                files[paths[case[-2:]][1]] += b"# changed manifest\n"
            elif case == "self-value":
                path = paths["B2"][1]
                files[path] = files[path].replace(expected["B2"]["manifest_sha256"].encode(), changed.encode())
            elif case == "external-pin":
                study["software_identity"]["baseline_manifest_sha256"]["B1"] = changed
                request = pin()
            elif case.startswith("upstream-"):
                # Reissue B3 and the study so only the upstream reference is inconsistent.
                path = paths["B3"][1]
                body = files[path].replace(expected["B3"]["manifest_sha256"].encode(), b"__SELF_HASH__")
                body = body.replace(expected["B2"][case.removeprefix("upstream-")].encode(), changed.encode())
                valid_self = sha(body)
                files[path] = body.replace(b"__SELF_HASH__", valid_self.encode())
                study["software_identity"]["baseline_manifest_sha256"]["B3"] = valid_self
                request = pin()
            elif case == "contract":
                files["pipeline/contracts.py"] += b"# changed contract\n"
            elif case == "runtime":
                actual = workflow._python_identity()
                patch.setattr(workflow, "_python_identity", lambda: dict(actual, version="generated-mismatch"))
            elif case == "specification":
                files["config/offline_ocr_batch_runtime_v1.json"] += b"\n"
            elif case == "package":
                version = workflow.metadata.version
                patch.setattr(workflow.metadata, "version", lambda name: "generated-mismatch" if name == "numpy"
                              else version(name))
            elif case == "study-bytes":
                files["generated-study"] += b" "
            elif case == "study-object":
                study["baseline_freeze_reference"] = "unapproved-generated-config"
            with pytest.raises(ValueError, match=message):
                if case == "matcher":
                    workflow.align(None, study, request, None, "generated-mismatch")
                else:
                    workflow.baseline(None, study, request, None)
            entry.assert_not_called()
            dispatch.assert_not_called()


@pytest.mark.parametrize("fault", [None, "duplicate", "missing", "bad-gate", "changed-binding", "order",
                                    "unbound-attempt", "bad-summary"])
def test_r03_generated_conventional_batch_bridge(tmp_path, fault):
    from scripts.offline_ocr_batch_v1 import json_bytes

    ordered = ["z", "e", "f", "u", "n"]
    statuses = ["COMPLETED", "COMPLETED", "FAILED", "UNAVAILABLE", "NOT_RUN"]
    attempt = write_artifact(tmp_path, "attempt.json", {
        "authorization_id": "inert-attempt", "authorization_sha256": sha(b"auth"),
        "approval_signatures": {"leng-wei-heng": sha(b"leng"), "tai-yong-xin": sha(b"tai")},
    })
    acquisition = {"authorization_id": "inert-attempt", "authorization_sha256": sha(b"auth"),
                   "consumed_sha256": attempt["sha256"], "receipt_ids": ordered}
    empty = {"rec_texts": [], "rec_scores": [], "rec_polys": []}
    recognized = {"rec_texts": ["MILK", "RICE"], "rec_scores": [0.9, 0.8],
                  "rec_polys": [[[0,0],[7,0],[7,4]], [[8,7],[15,7],[15,13]]]}
    environment, source = {"runtime": "generated"}, {"sha256": sha(b"source")}
    roster, gates, images, rows = {}, {}, [], []
    for key, status in zip(ordered, statuses, strict=True):
        original, png = sha(key.encode()), None if key == "u" else sha((key+"p").encode())
        roster[key] = {"capture_id": "cap-"+key, "original_sha256": original, "png_sha256": png}
        geom = {"width": 32, "height": 16}
        raster = None if png is None else dict(geom, sha256=sha((key+"b").encode()))
        binding = {"image_id":key, "capture_id": "cap-"+key, "original": {"sha256":original},
                   "processed_png": None if png is None else dict(geom, sha256=png), "bgr8":raster}
        images.append(binding)
        rows.append(json_bytes(dict(binding, environment=environment, source_manifest=source,
                     status=status, error=None if status=="COMPLETED" else "FIXTURE_REFUSAL",
                     recognition=recognized if key=="z" else empty if key=="e" else None)))
        gates[key] = {"recognition_row_sha256":sha(rows[-1]), "gate_policy_reference":GATE_POLICY,
                      "result":{"gate_result_id":"gate-"+key, "receipt_id":key,
                                "decision":"SUFFICIENT" if key=="z" else "INSUFFICIENT",
                                "reasons":[] if key=="z" else ["ACQUISITION_"+status]}}
    if fault == "order":
        rows.reverse()
    if fault == "duplicate":
        rows[1] = rows[0]
    if fault == "missing":
        rows.pop()
    if fault == "changed-binding":
        roster["z"]["capture_id"] = "invalid"
    if fault == "bad-gate":
        gates["z"]["recognition_row_sha256"] = "a"*64
    preflight = write_artifact(tmp_path, "preflight.json", {
        "scope": "research", "schema": "pantryproof-offline-ocr-batch-preflight-v1",
        "acquisition":acquisition,"images":images,"environment":environment,
        "source_manifest":source,"processing_profile_reference":PROFILE,
    })
    raw = write_artifact(tmp_path, "recognition.jsonl", b"".join(rows))
    summary = write_artifact(tmp_path, "summary.json", {
        "scope":"research", "schema":"pantryproof-offline-ocr-batch-summary-v1",
        "total":len(ordered), "completed": 8 if fault=="bad-summary" else 2, "status":"INCOMPLETE",
        "halt_reason":"FIXTURE", "recognition_sha256":raw["sha256"],"preflight_sha256":preflight["sha256"],
    })
    params = dict(conventional_batch=True, recognition=raw, preflight=preflight, summary=summary, attempt=attempt,
                  acquisition=dict(acquisition, authorization_id="incorrect") if fault=="unbound-attempt" else acquisition,
                  processing_profile_reference=PROFILE, gate_policy_reference=GATE_POLICY,
                  ordered_receipt_ids=ordered, gate_evidence=write_artifact(tmp_path, "gate-evidence.json", gates))
    out = tmp_path/"bridge"
    out.mkdir()
    if fault:
        with pytest.raises(ValueError):
            export.batch_to_captures(params, roster, out)
        assert not list(out.iterdir())
        return
    captures = export.batch_to_captures(params, roster, out)
    store = output_folder(tmp_path)
    pin = export.assemble(dict(params, captures_and_gates=captures), roster, store)
    assembled = {item.source.receipt_id: item.source for item in read_ocr(pin, roster)}
    assert [assembled[k].processing_status.value for k in ordered] == [
        "OCR_COMPLETED","OCR_COMPLETED","OCR_FAILED","RECEIVED","RECEIVED"]
    assert [t.original_text for t in assembled["z"].tokens] == recognized["rec_texts"]
    assert tuple((point.x, point.y) for point in assembled["z"].tokens[0].polygon) == ((0,0),(7,0),(7,4))
    assert assembled["u"].provenance.content_sha256 == roster["u"]["original_sha256"]
    assert assembled["n"].gate_result.reasons == ("ACQUISITION_NOT_RUN",)

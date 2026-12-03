from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
from threading import Event
from time import monotonic
from types import SimpleNamespace

from PIL import Image
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pipeline import backend_local_image_receipt_v0 as backend
from pipeline import subprocess_ocr_provider as conventional
from scripts import offline_ocr_batch_v1 as batch


def bytes_pin(path):
    return {"length": path.stat().st_size, "sha256": batch.file_sha(path)}


def write_json(path, value):
    path.write_bytes(batch.json_bytes(value))
    return batch.file_sha(path)


def image(path, size=(8, 8), color=(1, 2, 3)):
    with Image.new("RGB", size, color) as frame:
        frame.save(path)
    return {"image_id": path.stem, "source_path": str(path.resolve()), "source_sha256": batch.file_sha(path)}


def input_manifest(tmp_path, images, scope="smoke"):
    path = tmp_path / "input.json"
    return path, write_json(path, {"schema": "pantryproof-offline-ocr-batch-input-v1", "scope": scope, "images": images})


def context():
    return backend.LocalImageProcessingContextV0(monotonic() + 30, Event())


@pytest.mark.parametrize("scope", ["smoke", "research"])
def test_input_manifest_and_binding(tmp_path, scope):
    item = image(tmp_path / "fixture.png")
    parsed_scope, images = batch._inputs(*input_manifest(tmp_path, [item], scope))
    request, binding = batch._request_and_binding(images[0], context())
    assert parsed_scope == scope
    assert request.image_sha256 == binding["original"]["sha256"] == binding["processed_png"]["sha256"]
    assert binding["original"]["byte_length"] == len(request.encoded_image)
    assert binding["bgr8"] == {"sha256": sha256(bytes([3, 2, 1]) * 64).hexdigest(), "width": 8, "height": 8}


def test_separately_pinned_png_preserves_original_dimensions(tmp_path):
    original = image(tmp_path / "original.jpg", (12, 8))
    processed = image(tmp_path / "processed.png")
    original.update(png_path=processed["source_path"], png_sha256=processed["source_sha256"])
    _, images = batch._inputs(*input_manifest(tmp_path, [original]))
    _, binding = batch._request_and_binding(images[0], context())
    assert binding["original"]["width"] == 12
    assert binding["processed_png"]["width"] == 8
    assert binding["processed_png"]["sha256"] != binding["original"]["sha256"]


@pytest.mark.parametrize("case,code", [
    ("missing", "INPUT_FILE_MISSING"), ("same-id", "DUPLICATE_IMAGE_ID"),
    ("same-path", "DUPLICATE_IMAGE_PATH"), ("hardlink", "DUPLICATE_IMAGE_PATH"),
])
def test_bad_input_manifest(tmp_path, case, code):
    first = image(tmp_path / "one.png")
    second = image(tmp_path / "two.png")
    if case == "missing":
        Path(second["source_path"]).unlink()
    elif case == "same-id":
        second["image_id"] = first["image_id"]
    elif case == "same-path":
        second["source_path"] = first["source_path"]
    elif case == "hardlink":
        path = Path(second["source_path"])
        path.unlink()
        os.link(first["source_path"], path)
    with pytest.raises(batch.BatchRefusal, match=code):
        batch._inputs(*input_manifest(tmp_path, [first, second]))


@pytest.mark.parametrize("case,code", [
    ("hash", "INPUT_HASH_MISMATCH"), ("substitution", "INPUT_HASH_MISMATCH"),
    ("dimensions", "INPUT_IMAGE_INVALID"), ("jpeg", "PROCESSING_PNG_REQUIRED"),
])
def test_bad_image_content(tmp_path, case, code):
    path = tmp_path / ("one.jpg" if case == "jpeg" else "one.png")
    row = image(path, (10000, 1) if case == "dimensions" else (8, 8))
    if case == "hash":
        row["source_sha256"] = "0" * 64
    _, images = batch._inputs(*input_manifest(tmp_path, [row]))
    if case == "substitution":
        image(path, color=(4, 5, 6))
    with pytest.raises(batch.BatchRefusal, match=code):
        batch._request_and_binding(images[0], context())


@pytest.fixture
def asset_paths(tmp_path, monkeypatch):
    expected = json.loads(batch.ASSETS.read_bytes())
    relative = "paddlex/configs/pipelines/OCR.yaml"
    config = tmp_path / relative
    config.parent.mkdir(parents=True)
    config.write_bytes(b"test-config")
    expected["configuration"] = {**bytes_pin(config), "installed_site_packages_relative_path": relative}
    paths = [config]
    for model in expected["models"].values():
        directory = tmp_path / model["name"]
        directory.mkdir()
        paths.append(directory)
        for pin in model["files"]:
            path = directory / pin["name"]
            path.write_bytes(pin["name"].encode())
            pin.update(bytes_pin(path))
    spec = tmp_path / "assets.json"
    write_json(spec, expected)
    monkeypatch.setattr(batch, "ASSETS", spec)
    monkeypatch.setattr(batch, "_runtime", lambda _: {"site_packages": str(tmp_path)})
    return paths


@pytest.mark.parametrize("case,code", [
    ("missing", "MODEL_FILE_MISSING"), ("model", "MODEL_PIN_MISMATCH"),
    ("configuration", "CONFIGURATION_PIN_MISMATCH"),
])
def test_bad_environment_files(asset_paths, case, code):
    config, detector, _ = asset_paths
    if case == "missing":
        (detector / "inference.yml").unlink()
    elif case == "model":
        (detector / "inference.yml").write_bytes(b"Xnference.yml")
    else:
        config.write_bytes(b"Best-config")
    with pytest.raises(batch.BatchRefusal, match=code):
        batch._verify_environment(*map(str, asset_paths))


def test_wrong_runtime(monkeypatch):
    monkeypatch.setattr(batch.sys, "version_info", (3, 14, 0))
    with pytest.raises(batch.BatchRefusal, match="RUNTIME_MISMATCH"):
        batch._runtime({})


def test_authorized_adapter_refuses_credential_environment_without_reading_value(monkeypatch):
    @contextmanager
    def admit(_):
        yield object()

    def forbidden(*_args, **_kwargs):
        pytest.fail("Credential value read or provider setup after credential guard")

    class EnvironmentNames:
        def __iter__(self):
            yield "PANTRYPROOF_RECEIPT_TOKEN"

        __getitem__ = forbidden

    monkeypatch.setattr(batch, "_authorization", admit)
    monkeypatch.setattr(batch, "os", SimpleNamespace(environ=EnvironmentNames()))
    monkeypatch.setattr(batch, "_new_output", forbidden)
    monkeypatch.setattr(conventional, "SubprocessOcrProvider", forbidden)
    with pytest.raises(batch.BatchRefusal, match=r"^CREDENTIAL_ENVIRONMENT_REFUSED$"):
        batch._execute(None, "unused")


def completion(request, **payload):
    return backend.RetainedLocalImageRecognitionV0(request, request.image_sha256, 8, 8, payload)


@pytest.mark.parametrize("case,code", [
    ("refusal", "PROCESSOR_UNAVAILABLE"), ("exception", "OCR_EXECUTION_FAILED"),
    ("unequal", "RECOGNITION_INVALID"), ("polygon", "RECOGNITION_INVALID"),
    ("empty-polygon", "RECOGNITION_INVALID"), ("missing", "RECOGNITION_FIELDS_INVALID"),
    ("binding", "OCR_SOURCE_BINDING_MISMATCH"),
])
def test_bad_provider_result(tmp_path, case, code):
    _, images = batch._inputs(*input_manifest(tmp_path, [image(tmp_path / "sample.png")]))
    request, binding = batch._request_and_binding(images[0], context())

    def provider(request, _):
        if case == "refusal":
            raise backend.LocalImageProcessingRefusal("PROCESSOR_UNAVAILABLE")
        if case == "exception":
            raise OSError("fixture receipt text must stay private")
        fields = {"rec_texts": ["fixture"], "rec_scores": [0.8], "rec_polys": [[[0, 0], [7, 0], [7, 7]]]}
        if case == "unequal":
            fields["rec_scores"] = []
        elif case == "polygon":
            fields["rec_polys"][0][0] = [99, 3]
        elif case == "empty-polygon":
            fields["rec_polys"][0] = []
        elif case == "missing":
            fields.pop("rec_polys")
        result = completion(request, **fields)
        return replace(result, image_sha256="0" * 64) if case == "binding" else result

    with pytest.raises(batch.BatchRefusal, match=f"^{code}$"):
        batch._recognition(provider, request, binding, context())


def cli_args(tmp_path, asset_paths, monkeypatch):
    monkeypatch.setattr(batch, "_source_paths", lambda: [])
    source = tmp_path / "sources.json"
    sha = write_json(source, {"schema": "pantryproof-offline-ocr-batch-sources-v1", "files": []})
    monkeypatch.setattr(batch, "SOURCES", source)
    original = image(tmp_path / "fixture.png")
    path, input_sha = input_manifest(tmp_path, [original])
    return ["--input", str(path), "--input-sha256", input_sha, "--source-sha256", sha,
            "--configuration", str(asset_paths[0]), "--detector", str(asset_paths[1]),
            "--recognizer", str(asset_paths[2]), "--out", str(tmp_path / "out")]


def test_preflight_and_guard_have_no_network_or_process_side_effects(tmp_path, monkeypatch, asset_paths, capsys):
    args = cli_args(tmp_path, asset_paths, monkeypatch)
    monkeypatch.setattr(batch, "_new_output", lambda path: create_test_output(path))

    def forbidden(*_args, **_kwargs):
        pytest.fail("Forbidden network, CLI, credentials, subprocess or recognition access")

    from scripts import dev_local_image_backend_v0, serve_local_ocr
    from pipeline import real_receipt_http_service_v1

    original_get = type(os.environ).__getitem__

    def get_env(environment, key):
        if key.upper() == "PANTRYPROOF_RECEIPT_TOKEN":
            forbidden()
        return original_get(environment, key)

    monkeypatch.setattr(type(os.environ), "__getitem__", get_env)
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(serve_local_ocr, "main", forbidden)
    monkeypatch.setattr(dev_local_image_backend_v0, "main", forbidden)
    monkeypatch.setattr(dev_local_image_backend_v0, "_serve_prototype", forbidden)
    monkeypatch.setattr(dev_local_image_backend_v0, "_serve_approved", forbidden)
    monkeypatch.setattr(real_receipt_http_service_v1, "serve_development", forbidden)
    monkeypatch.setattr(conventional, "SubprocessOcrProvider", forbidden)
    assert batch.main(["run", *args]) == 2
    assert capsys.readouterr().err == "OFFLINE_BATCH_AUTHORIZATION_UNAVAILABLE\n"
    assert not (tmp_path / "out").exists()
    assert batch.main(["preflight", *args]) == 0
    assert capsys.readouterr().out.startswith("PREFLIGHT_PASSED ")
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["preflight.json"]


def create_test_output(value):
    path = Path(value)
    path.mkdir()
    return path


@pytest.mark.parametrize("case", ["success", "failure", "residue", "setup"])
def test_batch_with_mocked_admission_and_provider(tmp_path, monkeypatch, asset_paths, case):
    cli_args(tmp_path, asset_paths, monkeypatch)
    source = tmp_path / "sources.json"
    inputs = tmp_path / "input.json"
    prepared = batch.preflight(SimpleNamespace(
        source_sha256=batch.file_sha(source), input=str(inputs), input_sha256=batch.file_sha(inputs),
        configuration=str(asset_paths[0]), detector=str(asset_paths[1]), recognizer=str(asset_paths[2]),
    ))

    @contextmanager
    def admit(plan):
        assert plan is prepared
        yield SimpleNamespace(context=context, check=lambda: None)

    monkeypatch.setattr(batch, "_authorization", admit)
    monkeypatch.setattr(batch, "_new_output", create_test_output)

    def provider(_config, _detector, _recognizer, *, scratch_dir, batch_job):
        assert batch_job is True
        if case == "setup":
            raise OSError("sensitive provider startup diagnostic")

        def recognize(request, _context):
            child = scratch_dir / "mock-worker"
            child.mkdir()
            if case != "residue":
                child.rmdir()
            if case == "failure":
                raise RuntimeError("private receipt content")
            return completion(request, rec_texts=["z", "a"], rec_scores=[0.25, 0.75],
                              rec_polys=[[[0, 0], [7, 0], [7, 7]], [[1, 1], [5, 1], [5, 5]]])

        return recognize

    monkeypatch.setattr(conventional, "SubprocessOcrProvider", provider)
    out = tmp_path / "out"
    assert batch._execute(prepared, str(out)) == (0 if case == "success" else 2)
    raw = (out / "recognition.jsonl").read_bytes()
    row = json.loads(raw)
    summary = json.loads((out / "summary.json").read_bytes())
    assert raw == batch.json_bytes(row)
    assert summary["recognition_sha256"] == sha256(raw).hexdigest()
    assert summary["preflight_sha256"] == batch.file_sha(out / "preflight.json")
    assert (out / "scratch").exists() is (case == "residue")
    assert summary["scratch_absent"] is (case != "residue")
    if case == "success":
        assert row["recognition"]["rec_texts"] == ["z", "a"]
        assert row["recognition"]["rec_scores"] == [0.25, 0.75]
        assert row["recognition"]["rec_polys"][1] == [[1, 1], [5, 1], [5, 5]]
    else:
        assert row["recognition"] is None
        assert row["error"] == {"failure": "OCR_EXECUTION_FAILED", "residue": "NATIVE_TEARDOWN_UNCONFIRMED",
                                "setup": "OCR_PROVIDER_SETUP_FAILED"}[case]
        assert b"private receipt content" not in raw and b"sensitive provider" not in raw


APPROVAL_NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
EVIDENCE_SHA = "a" * 64


def smoke_authorization(**updates):
    document = {"schema": batch.AUTHORIZATION_SCHEMA, "authorization_id": "generated-smoke-01", "scope": "smoke",
                "valid_from_utc": "2026-11-30T11:00:00Z", "expires_at_utc": "2026-11-30T13:00:00Z",
                "maximum_attempts": 1, "binding": {}, "offline_evidence_sha256": EVIDENCE_SHA}
    return {**document, **updates}


def canonical_sha(document):
    return sha256(batch._canonical_bytes(document)).hexdigest()


@pytest.mark.parametrize("raw,expected", [
    (b'{"outer":{"x":1,"x":2}}', "MANIFEST_DUPLICATE_KEY"), (b'{"x":"\xff"}', "CANONICAL_JSON_INVALID"),
    (b'{"x":NaN}', "CANONICAL_NUMBER_UNSUPPORTED"), (b'{"x":Infinity}', "CANONICAL_NUMBER_UNSUPPORTED"),
    (b'{"x":-Infinity}', "CANONICAL_NUMBER_UNSUPPORTED"), (b'{"x":1.0}', "CANONICAL_NUMBER_UNSUPPORTED"),
    (b'{"x":1e0}', "CANONICAL_NUMBER_UNSUPPORTED"), (b'{"x":9007199254740992}', "CANONICAL_NUMBER_UNSUPPORTED"),
    (b'{"x":"\\ud801"}', "CANONICAL_JSON_INVALID"), (b'{"x":}', "CANONICAL_JSON_INVALID"),
])
def test_canonicalization_refusals(raw, expected):
    with pytest.raises(batch.BatchRefusal, match=f"^{expected}$"):
        batch._canonical_record(raw)


def test_canonicalization_order_and_raw_hash_distinction():
    before = b'{ "z" : [2, 1], "a" : -0 }'
    after = b'{"a":0,"z":[2,1]}'
    assert sha256(before).hexdigest() != sha256(after).hexdigest()
    assert batch._canonical_record(before)[1] == batch._canonical_record(after)[1] == after


@pytest.mark.parametrize("updates,reason", [
    ({"scope": "research"}, "AUTHORIZATION_SCOPE_REFUSED"),
    ({"scope": "all"}, "AUTHORIZATION_SCOPE_REFUSED"),
    ({"maximum_attempts": True}, "AUTHORIZATION_ATTEMPT_BUDGET_REFUSED"),
    ({"expires_at_utc": "2026-11-30T12:00:00Z"}, "AUTHORIZATION_TIME_REFUSED"),
    ({"valid_from_utc": "2026-11-30T11:99:00Z"}, "AUTHORIZATION_TIME_REFUSED"),
])
def test_authorization_scope_and_window(updates, reason):
    document = smoke_authorization(**updates)
    with pytest.raises(batch.BatchRefusal, match=f"^{reason}$"):
        batch._verify_authorization(batch.json_bytes(document), canonical_sha(document), APPROVAL_NOW)


def test_research_execution_entry_fails_closed():
    with pytest.raises(batch.BatchRefusal, match=r"^AUTHORIZATION_SCOPE_REFUSED$"):
        batch._authorization(SimpleNamespace(report={"scope": "research"}))


@pytest.fixture
def detached_approval_fixture():
    doc = smoke_authorization()
    digest = canonical_sha(doc)
    keys = {name: Ed25519PrivateKey.generate() for name in ("generated-one", "generated-two")}
    roster = {name: batch.TrustedApprover(f"fixture-role-{index}", f"fixture-key-{index}", key.public_key().public_bytes_raw())
              for index, (name, key) in enumerate(keys.items())}

    def approval(name, **overrides):
        trusted = roster[name]
        meta = {"authorization_id": doc["authorization_id"], "authorization_sha256": digest,
                "approver": name, "role": trusted.role, "key_id": trusted.key_id, "signature_algorithm": "Ed25519",
                "decision": "APPROVED", "decided_at_utc": "2026-11-30T11:30:00Z", **overrides}
        signature = keys[name].sign(batch.APPROVAL_DOMAIN + batch._canonical_bytes(meta))
        return {**meta, "signature": signature.hex()}

    return doc, digest, roster, approval


def test_valid_signatures_and_authorization(detached_approval_fixture):
    doc, digest, roster, approval = detached_approval_fixture
    assert batch._verify_authorization(batch.json_bytes(doc), digest, APPROVAL_NOW) == doc
    verified = batch._verify_approvals(doc, digest, [batch.json_bytes(approval(name)) for name in roster],
                                       roster, APPROVAL_NOW, revoked_keys=set(), unusable_signatures=set())
    assert verified.keys() == roster.keys()
    assert all(batch.digest_ok(x) for x in verified.values())
    changed = {**doc, "binding": {"changed": True}}
    with pytest.raises(batch.BatchRefusal, match=r"^AUTHORIZATION_DIGEST_MISMATCH$"):
        batch._verify_authorization(batch.json_bytes(changed), digest, APPROVAL_NOW)


@pytest.mark.parametrize("case,reason", [
    ("invalid-signature", "APPROVAL_SIGNATURE_REFUSED"), ("unknown-key", "APPROVAL_KEY_UNKNOWN"),
    ("unknown-owner", "APPROVER_UNKNOWN"), ("role", "APPROVER_ROLE_REFUSED"),
    ("modified-metadata", "APPROVAL_SIGNATURE_REFUSED"), ("wrong-digest", "APPROVAL_AUTHORIZATION_MISMATCH"),
    ("duplicate", "APPROVAL_DUPLICATE"), ("missing", "APPROVAL_MISSING"), ("rejected", "APPROVAL_DECISION_REFUSED"),
    ("expired", "APPROVAL_TIME_REFUSED"), ("invalid-timestamp", "APPROVAL_TIME_REFUSED"),
    ("revoked", "APPROVAL_KEY_REVOKED"), ("used", "APPROVAL_REVOKED_OR_USED"),
    ("algorithm", "APPROVAL_ALGORITHM_REFUSED"), ("empty-trust", "APPROVAL_TRUST_ANCHOR_UNAVAILABLE"),
])
def test_detached_approval_rejections(detached_approval_fixture, case, reason):
    doc, digest, roster, approval = detached_approval_fixture
    first, second = roster
    choices = [approval(first), approval(second)]
    revoked, used, now = set(), set(), APPROVAL_NOW
    overrides = {
        "unknown-key": {"key_id": "unexpected-key"}, "unknown-owner": {"approver": "unexpected-owner"},
        "role": {"role": "unexpected-role"}, "wrong-digest": {"authorization_sha256": "1" * 64},
        "rejected": {"decision": "REJECTED"}, "invalid-timestamp": {"decided_at_utc": "2026-11-30T11:30:00+00:00"},
        "algorithm": {"signature_algorithm": "unknown"},
    }
    if case in overrides:
        choices[0] = approval(first, **overrides[case])
    elif case == "invalid-signature":
        choices[0]["signature"] = "00" * 64
    elif case == "modified-metadata":
        choices[0]["decided_at_utc"] = "2026-11-30T11:42:00Z"
    elif case == "duplicate":
        choices[1] = choices[0]
    elif case == "missing":
        choices.pop()
    elif case == "expired":
        now = datetime(2026, 11, 30, 13, tzinfo=timezone.utc)
    elif case == "revoked":
        revoked.add(roster[first].key_id)
    elif case == "used":
        used.add(sha256(bytes.fromhex(choices[0]["signature"])).hexdigest())
    else:
        roster = {}
    with pytest.raises(batch.BatchRefusal, match=f"^{reason}$"):
        batch._verify_approvals(doc, digest, map(batch.json_bytes, choices), roster, now,
                                revoked_keys=revoked, unusable_signatures=used)


@pytest.mark.parametrize("changes,code", [
    ({}, None), ({"isolated": False}, "OFFLINE_CONTROL_REFUSED"), ({"network_attempt": True}, "OFFLINE_CONTROL_REFUSED"),
    ({"listener": True}, "OFFLINE_LISTENER_REFUSED"), ({"verified_evidence_sha256": None}, "OFFLINE_EVIDENCE_REFUSED"),
    ({"isolated": None}, "OFFLINE_CONTROL_REFUSED"),
])
def test_offline_controls(changes, code):
    values = {"approved_evidence_sha256": EVIDENCE_SHA, "verified_evidence_sha256": EVIDENCE_SHA,
              "isolated": True, "listener": False, "network_attempt": False, **changes}
    if code is None:
        batch._verify_offline_observation(**values)
    else:
        with pytest.raises(batch.BatchRefusal, match=f"^{code}$"):
            batch._verify_offline_observation(**values)


def test_atomic_consumption_rejects_replay_and_concurrent_entry(tmp_path):
    def contender():
        try:
            return batch._consume_attempt(tmp_path, "fixture", "1" * 64, {"test-signer": "2" * 64})
        except batch.BatchRefusal as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = tuple(executor.map(lambda _: contender(), range(4)))
    paths = [result for result in results if isinstance(result, Path)]
    assert len(paths) == 1
    assert results.count("AUTHORIZATION_ALREADY_CONSUMED") == 3
    assert contender() == "AUTHORIZATION_ALREADY_CONSUMED"
    assert json.loads(paths[0].read_bytes())["authorization_sha256"] == "1" * 64


@pytest.mark.parametrize("case,code", [
    ("ok", None), ("input", "BATCH_BINDING_REFUSED"), ("source", "BATCH_BINDING_REFUSED"),
    ("runtime", "BATCH_BINDING_REFUSED"), ("model", "BATCH_BINDING_REFUSED"),
    ("configuration", "BATCH_BINDING_REFUSED"), ("output", "PRIVATE_OUTPUT_REFUSED"),
    ("provenance", "SYNTHETIC_PROVENANCE_REFUSED"), ("tampering", "INPUT_MANIFEST_MISMATCH"),
    ("asset-after-preflight", "MODEL_PIN_MISMATCH"),
])
def test_smoke_binding(tmp_path, monkeypatch, asset_paths, case, code):
    cli_args(tmp_path, asset_paths, monkeypatch)
    input_path = tmp_path / "input.json"
    prepared = batch.preflight(SimpleNamespace(
        source_sha256=batch.file_sha(batch.SOURCES), input=str(input_path), input_sha256=batch.file_sha(input_path),
        configuration=str(asset_paths[0]), detector=str(asset_paths[1]), recognizer=str(asset_paths[2]),
    ))
    report = prepared.report
    monkeypatch.setattr(batch, "ROOT", tmp_path / "different-checkout")
    out = tmp_path / "approved-out"
    binding = json.loads(batch.json_bytes({
        "input_manifest": {**report["input_manifest"], "length": input_path.stat().st_size},
        "source_manifest": report["source_manifest"], "environment": report["environment"], "images": report["images"],
        "paths": [{"image_id": i.image_id, "source": str(i.source), "png": str(i.png)} for i in prepared.images],
        "output_directory": str(out), "custody_sha256": EVIDENCE_SHA,
    }))
    trusted_images = [{"image_id": i.image_id, "source_sha256": i.source_sha256, "png_sha256": i.png_sha256}
                      for i in prepared.images]
    if case == "input":
        binding["input_manifest"]["sha256"] = "c" * 64
    elif case == "source":
        binding["source_manifest"]["sha256"] = "c" * 64
    elif case == "runtime":
        binding["environment"]["runtime_manifest"]["sha256"] = "c" * 64
    elif case == "model":
        binding["environment"]["models"]["detector"]["files"][0]["sha256"] = "c" * 64
    elif case == "configuration":
        binding["environment"]["configuration"]["sha256"] = "c" * 64
    elif case == "output":
        out = tmp_path / "replacement-out"
    elif case == "provenance":
        trusted_images = []
    elif case == "tampering":
        input_path.write_bytes(input_path.read_bytes() + b"\n")
    elif case == "asset-after-preflight":
        (asset_paths[1] / "inference.yml").write_bytes(b"Xnference.yml")
    authorization = smoke_authorization(binding=binding)

    def verify():
        batch._verify_smoke_binding(authorization, prepared, str(out), synthetic_images=trusted_images,
                                    verified_custody_sha256=EVIDENCE_SHA)

    if code:
        with pytest.raises(batch.BatchRefusal, match=f"^{code}$"):
            verify()
    else:
        verify()
    assert not out.exists()


def test_provider_source_pin_tampering(tmp_path, monkeypatch):
    monkeypatch.setattr(batch, "_source_paths", lambda: ["provider.py"])
    source = tmp_path / "provider.py"
    source.write_bytes(b"# generated provider fixture")
    manifest = tmp_path / "sources.json"
    digest = write_json(manifest, {"schema": "pantryproof-offline-ocr-batch-sources-v1",
                                  "files": [{"path": source.name, **bytes_pin(source)}]})
    monkeypatch.setattr(batch, "ROOT", tmp_path)
    monkeypatch.setattr(batch, "SOURCES", manifest)
    assert batch._source_manifest(digest)["sha256"] == digest
    source.write_bytes(b"# modified provider fixture!")
    with pytest.raises(batch.BatchRefusal, match=r"^SOURCE_PIN_MISMATCH$"):
        batch._source_manifest(digest)


def test_execution_window_caps_image_deadline_and_refuses_expiry(monkeypatch):
    monkeypatch.setattr(batch, "monotonic", lambda: 30.0)
    window = batch.ExecutionWindow(32.0, 10.0, Event())
    assert window.context().deadline == 32.0
    monkeypatch.setattr(batch, "monotonic", lambda: 32.0)
    with pytest.raises(batch.BatchRefusal, match=r"^DEADLINE_EXCEEDED$"):
        window.context()


@pytest.mark.parametrize("case,expected", [
    ("success", None), ("cancel-before", "CANCELLED"), ("cancel-during", "CANCELLED"), ("cancel-after", "CANCELLED"),
    ("isolation-loss", "OFFLINE_CONTROL_REFUSED"), ("provider-failure", "OCR_EXECUTION_FAILED"),
    ("teardown-unconfirmed", "NATIVE_TEARDOWN_UNCONFIRMED"), ("startup", "OCR_ENGINE_FAILURE"),
    ("expiry", "DEADLINE_EXCEEDED"), ("setup", "OCR_PROVIDER_SETUP_FAILED"),
])
def test_mocked_order_consumption_and_dispatch_stop(tmp_path, monkeypatch, asset_paths, case, expected):
    cli_args(tmp_path, asset_paths, monkeypatch)
    input_path, input_sha = input_manifest(tmp_path, [image(tmp_path / name) for name in ("z.png", "a.png")])
    prepared = batch.preflight(SimpleNamespace(
        source_sha256=batch.file_sha(batch.SOURCES), input=str(input_path), input_sha256=input_sha,
        configuration=str(asset_paths[0]), detector=str(asset_paths[1]), recognizer=str(asset_paths[2]),
    ))
    cancel = Event()
    if case == "cancel-before":
        cancel.set()
    window = batch.ExecutionWindow(monotonic() + 30, 10, cancel)
    calls = []
    marker = tmp_path / "fixture.consumed.json"

    @contextmanager
    def admit(_):
        batch._consume_attempt(tmp_path, "fixture", "1" * 64, {"generated-owner": "2" * 64})

        def check():
            window.check()
            if case == "isolation-loss" and calls:
                raise batch.BatchRefusal("OFFLINE_CONTROL_REFUSED")

        yield SimpleNamespace(check=check, context=window.context)

    def construct(*_args, **_kwargs):
        assert marker.is_file()
        if case == "setup":
            raise OSError

        def recognize(request, processing_context):
            calls.append(request.presentation.receipt_id)
            if case in {"cancel-during", "cancel-after"}:
                cancel.set()
                if case == "cancel-during":
                    backend._checkpoint(processing_context)
            elif case == "startup":
                raise backend.LocalImageProcessingRefusal("OCR_ENGINE_FAILURE")
            elif case == "expiry":
                raise backend.LocalImageProcessingRefusal("DEADLINE_EXCEEDED")
            elif case == "provider-failure":
                raise RuntimeError("generated sensitive string")
            elif case == "teardown-unconfirmed":
                raise backend.LocalImageProcessingRefusal("NATIVE_TEARDOWN_UNCONFIRMED")
            return completion(request, rec_texts=[calls[-1]], rec_scores=[0.8], rec_polys=[[[0, 0], [7, 0], [7, 7]]])

        return recognize

    monkeypatch.setattr(batch, "_authorization", admit)
    monkeypatch.setattr(batch, "_new_output", create_test_output)
    monkeypatch.setattr(conventional, "SubprocessOcrProvider", construct)
    out = tmp_path / "out"
    assert batch._execute(prepared, str(out)) == (0 if expected is None else 2)
    rows = [json.loads(line) for line in (out / "recognition.jsonl").read_bytes().splitlines()]
    assert [r["image_id"] for r in rows] == ["z", "a"]
    if expected is None:
        assert [r["recognition"]["rec_texts"] for r in rows] == [["z"], ["a"]]
    else:
        assert [r["status"] for r in rows] == ["FAILED", "NOT_RUN"]
        assert all(r["error"] == expected for r in rows)
        assert calls == ([] if case in ("cancel-before", "setup") else ["z"])
    assert marker.exists()
    assert not (out / "scratch").exists()
    with pytest.raises(batch.BatchRefusal, match=r"^AUTHORIZATION_ALREADY_CONSUMED$"):
        batch._execute(prepared, str(tmp_path / "retry"))


@pytest.mark.parametrize("fault", ["clean", "missing", "legacy", "wrong", "runner", "provider", "closure"])
def test_J10_fixed_successor_and_generated_closure(tmp_path, monkeypatch, fault):
    assert batch.SOURCES.name == "offline_ocr_batch_sources_job_v1.json"
    assert batch.file_sha(batch.LEGACY_SOURCES) == batch.LEGACY_SHA256
    assert batch.file_sha(batch.ASSETS) == "7ce4b331c072346423a0592585487e842e25b10b2bc05640463f8ba4ffc2c503"
    paths = batch._source_paths()
    assert len(paths) == len(set(paths)) == 90
    pins = []
    for relative in paths:
        path = tmp_path / relative
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(relative.encode("utf-8"))
        pins.append(dict(path=relative, **bytes_pin(path)))
    manifest = tmp_path / batch.SOURCES.name
    if fault == "closure":
        pins.pop()
    digest = write_json(manifest, dict(schema="pantryproof-offline-ocr-batch-sources-v1", files=pins))
    monkeypatch.setattr(batch, "ROOT", tmp_path)
    monkeypatch.setattr(batch, "SOURCES", manifest)
    if fault == "missing":
        manifest.unlink()
    elif fault == "legacy":
        manifest.write_bytes(batch.LEGACY_SOURCES.read_bytes())
        digest = batch.LEGACY_SHA256
    elif fault == "wrong":
        digest = "f" * 64
    elif fault in ("runner", "provider"):
        changed = "scripts/offline_ocr_batch_v1.py" if fault == "runner" else "pipeline/subprocess_ocr_provider.py"
        (tmp_path / changed).write_bytes(b"modified")
    if fault == "clean":
        assert batch._source_manifest(digest) == dict(path=str(manifest), sha256=digest)
    else:
        with pytest.raises(batch.BatchRefusal):
            batch._source_manifest(digest)


def test_J10_checkout_candidate_matches_authorized_sources():
    candidate = json.loads(batch.SOURCES.read_bytes())
    assert [entry["path"] for entry in candidate["files"]] == batch._source_paths()
    sources = {entry["path"]: entry for entry in candidate["files"]}
    for rel in ("pipeline/subprocess_ocr_provider.py", "scripts/offline_ocr_batch_v1.py"):
        assert sources[rel] == {"path": rel, **bytes_pin(batch.ROOT / rel)}
    stale = [p for p in sources if bytes_pin(batch.ROOT / p)["sha256"] != sources[p]["sha256"]]
    digest = batch.file_sha(batch.SOURCES)
    if stale:
        with pytest.raises(batch.BatchRefusal, match="^SOURCE_PIN_MISMATCH$"):
            batch._source_manifest(digest)
    else:
        assert batch._source_manifest(digest)["sha256"] == digest


@pytest.mark.parametrize("scope,reason", [("research", "AUTHORIZATION_SCOPE_REFUSED"),
                                           ("smoke", "OFFLINE_BATCH_AUTHORIZATION_UNAVAILABLE")])
def test_J09_live_refusal_precedes_attempt_and_dispatch(tmp_path, monkeypatch, scope, reason):
    generated = [image(tmp_path / name) for name in ("a.png", "b.png")]
    prepared = SimpleNamespace(report={"scope": scope}, images=generated)
    def forbidden(*args, **kwargs):
        pytest.fail("Refused request reached consumption, provider, or output")
    for name in ("_consume_attempt", "_provider", "_new_output"):
        monkeypatch.setattr(batch, name, forbidden)
    with pytest.raises(batch.BatchRefusal, match=f"^{reason}$"):
        batch._execute(prepared, str(tmp_path / "out"))
    assert {p.name for p in tmp_path.iterdir()} == {"a.png", "b.png"}


@pytest.mark.parametrize("orientation", range(1, 9))
def test_r03_prepare_generated_orientation(orientation):
    from io import BytesIO
    from PIL import ImageOps

    stream = BytesIO()
    with Image.new("RGB" if orientation % 2 else "L", (37, 23), 144) as frame:
        exif = frame.getexif()
        exif[274] = orientation
        frame.save(stream, format="JPEG", exif=exif)
    raw = stream.getvalue()
    png, record = batch._prepare_research_raster(
        raw, {"image_id": "fixture", "capture_id": "capture", "format": "JPEG", "sha256": sha256(raw).hexdigest()},
        context(),
    )
    geometry = record["geometry"]
    assert geometry["exif_orientation"] == orientation
    with Image.open(BytesIO(raw)) as source, Image.open(BytesIO(png)) as result:
        oriented = ImageOps.exif_transpose(source).convert("RGB")
        assert result.size == oriented.size == tuple(geometry["oriented_dimensions"])
        assert result.tobytes() == oriented.tobytes()
        assert record["bgr8"]["sha256"] == sha256(result.tobytes("raw", "BGR")).hexdigest()
        assert record["processed_png"]["sha256"] == sha256(png).hexdigest()
        assert record["original"]["sha256"] == sha256(raw).hexdigest()
    a,b,c,d,e,f = geometry["original_to_oriented_affine"]
    corners = {(a*x+b*y+c,d*x+e*y+f) for x in (0,37) for y in (0,23)}
    assert corners == {(x,y) for x in (0,oriented.width) for y in (0,oriented.height)}
    assert geometry["resize_dimensions"] == [list(oriented.size)]


def test_r03_prepare_fallback_reuses_first_resized_raster():
    from io import BytesIO
    from random import Random

    source = BytesIO()
    dimensions = (1801, 1300)
    data = Random(832).randbytes(dimensions[0] * dimensions[1] * 3)
    with Image.frombytes("RGB", dimensions, data) as rgb:
        rgb.save(source, format="PNG")
    png, record = batch._prepare_research_raster(
        source.getvalue(), {"image_id": "fixture", "capture_id": "capture", "format": "PNG",
                            "sha256": sha256(source.getvalue()).hexdigest()}, context())
    assert len(record["geometry"]["resize_dimensions"]) == 2
    expected = BytesIO()
    with Image.frombytes("RGB", dimensions, data) as rgb:
        for limit in (1600,1200):
            rgb.thumbnail((limit,limit), Image.Resampling.LANCZOS)
        rgb.save(expected, format="PNG", optimize=False, compress_level=6)
    assert png == expected.getvalue()
    assert max(record["geometry"]["resize_dimensions"][0]) == 1600
    assert max(record["geometry"]["resize_dimensions"][1]) == 1200


@pytest.mark.parametrize("kind", ["invalid", "unsupported", "oversized", "alpha"])
def test_r03_generated_raster_refusals_and_png_alpha(kind, monkeypatch):
    from io import BytesIO

    stream = BytesIO()
    mode, fmt = ("CMYK", "JPEG") if kind == "unsupported" else ("RGBA", "PNG")
    with Image.new(mode, (4, 6), (89, 0, 15, 0)) as image:
        image.save(stream, format=fmt)
    if kind == "oversized":
        monkeypatch.setattr(batch, "_RESEARCH_PNG_LIMIT", 1)
    raw = b"not an image" if kind == "invalid" else stream.getvalue()
    row = {"image_id": "fixture", "capture_id": "capture", "format": fmt, "sha256": sha256(raw).hexdigest()}
    if kind == "alpha":
        png, _ = batch._prepare_research_raster(raw, row, context())
        with Image.open(BytesIO(png)) as raster:
            assert raster.getpixel((0, 0)) == (255,255,255)
    else:
        with pytest.raises((OSError, batch.BatchRefusal)):
            batch._prepare_research_raster(raw, row, context())


@pytest.fixture
def r03_grant(tmp_path, monkeypatch):
    from datetime import timedelta

    originals = tmp_path / "originals"
    originals.mkdir()
    metadata = tmp_path / "metadata"
    metadata.mkdir()
    consumption = tmp_path / "consumption"
    consumption.mkdir()
    output_root = tmp_path / "private"
    output_root.mkdir()
    def pin(name, body):
        path = metadata / (name + ".json")
        write_json(path, body)
        return {**bytes_pin(path), "path": str(path)}

    images = []
    for key in ("z", "a"):
        filename = originals / (key + ".jpg")
        with Image.new("RGB", (12,10), (22,40,59 if key == "z" else 93)) as rgb:
            rgb.save(filename, format="JPEG")
        images.append({"image_id": key, "capture_id": "cap-" + key, "path": str(filename),
                       "format": "JPEG", **bytes_pin(filename)})
    now = datetime.now(timezone.utc)
    start, expires = ((now + timedelta(minutes=offset)).strftime("%Y-%m-%dT%H:%M:%SZ") for offset in (-2, 10))
    keys = {owner: Ed25519PrivateKey.generate() for owner in ("leng-wei-heng", "tai-yong-xin")}
    owners = {name: {"public_key_hex": key.public_key().public_bytes_raw().hex(),
                     "key_id": name + "-key", "role": name + "-role", "scopes": list(batch.RESEARCH_DOMAINS)}
              for name, key in keys.items()}
    registry = {"schema": "pantryproof-research03-verified-registry-v1", "registry_reference": "gen-registry",
                "valid_from_utc": start, "expires_at_utc": expires, "owners": owners, "revoked_keys": [],
                "unusable_signatures": []}
    actual = {"configuration": {"path": "fixture-config"}, "models": {
        "detector": {"installed_directory": "fixture-det"}, "recognizer": {"installed_directory": "fixture-rec"}
    }}
    roster_identity = canonical_sha(images)
    codec_file = pin("codec-file", {})
    codec = pin("codec-pin", {"schema": "pantryproof-research03-codec-pins-v1", "files": [codec_file]})
    offline = pin("offline", {})
    source = {"sha256": "f"*64, "path": "fixture"}
    policy = dict(host="FACHOLE", operator_sid="S-1-5-99", authority="generated", output_root=str(output_root),
                  metadata_root=str(metadata), input_root=str(originals), consumption_root=str(consumption),
                  registry_reference=registry["registry_reference"], registry=pin("registry", registry),
                  rosters={"data":{"all":{"training":roster_identity}}}, transform_reference="generated-transform",
                  consent_reference="generated-consent", custody_reference="generated-custody",
                  valid_from_utc=start, expires_at_utc=expires, offline_evidence_sha256=offline["sha256"],
                  decoder_encoder_evidence=codec)
    binding = dict(dataset_id="data", cohort_id="all", partition_id="training", consent_reference=policy["consent_reference"],
                  custody_reference=policy["custody_reference"], host="FACHOLE", operator_sid=policy["operator_sid"],
                  source_manifest=source, environment=actual, profile=batch.RESEARCH_PROFILE,
                  transform_reference=policy["transform_reference"], offline_evidence=offline,
                  decoder_encoder_evidence=codec, input_root=str(originals), output_directory=str(output_root/"prepared"),
                  approved_formats=["JPEG"], roster=images, exclusions=pin("exclusions", {}),
                  eligibility=pin("eligible", {"dataset_id":"data","dataset_tier":"TIER_A",
                    "partitions":[{"partition_id":"training"}], "cohorts":[{"cohort_id":"all","receipt_ids":["a","z"]}],
                    "receipts":[{"partition_id":"training","receipt_id":key} for key in ("a","z")]}))
    monkeypatch.setattr(batch, "_fixed_research_trust", lambda: (policy, "FACHOLE", policy["operator_sid"]))
    monkeypatch.setattr(batch, "_source_manifest", lambda _: source)
    monkeypatch.setattr(batch, "_verify_environment", lambda *args: actual)
    monkeypatch.setattr(batch, "_research_observation", lambda *_: None)

    def signed(mode, values, *, wrong_domain=False, expired=False, forged=False):
        doc = {"schema": mode, "scope": "research", "authority": "generated",
               "authorization_id": "gen-prep" if mode == batch.RESEARCH_PREPARATION else "gen-ocr",
               "valid_from_utc": start, "expires_at_utc": start if expired else expires, "maximum_attempts": 1,
               "binding": values, "offline_evidence_sha256": offline["sha256"]}
        canonical = canonical_sha(doc)
        approvals = []
        for owner, private in keys.items():
            decision = {"authorization_id":doc["authorization_id"], "authorization_sha256":canonical,
                        "approver": owner,"role": owners[owner]["role"],"key_id":owners[owner]["key_id"],
                        "signature_algorithm":"Ed25519","decision":"APPROVED","decided_at_utc":start}
            domain = batch.APPROVAL_DOMAIN if wrong_domain else batch.RESEARCH_DOMAINS[mode]
            signature = private.sign(domain + batch._canonical_bytes(decision)).hex()
            approvals.append(pin(doc["authorization_id"] + owner, dict(decision, signature="a"*128 if forged else signature)))
        envelope = pin(doc["authorization_id"] + "-envelope",
                       {"authorization":dict(pin(doc["authorization_id"]+"-auth", doc), canonical_sha256=canonical),
                        "approvals":approvals})
        return envelope, canonical
    return SimpleNamespace(binding=binding, policy=policy, signed=signed, registry=registry, pin=pin,
                           originals=originals, consumption=consumption, output_root=output_root)


@pytest.mark.parametrize("fault", ["absent", "bad-pin", "wrong-host", "wrong-operator", "wrong-domain", "wrong-scope",
                                   "order", "duplicate", "reserved", "off-custody", "revoked", "expired", "forged"])
def test_r03_generated_admission_refuses_before_original_access(r03_grant, monkeypatch, fault):
    f = r03_grant
    binding = dict(f.binding)
    if fault == "wrong-host":
        binding["host"] = "OTHER"
    if fault == "wrong-operator":
        binding["operator_sid"] = "S-1-5-12"
    if fault == "order":
        binding["roster"] = list(reversed(binding["roster"]))
    if fault == "duplicate":
        binding["roster"] = [binding["roster"][0]] * 2
    if fault == "reserved":
        binding["exclusions"] = f.pin("restricted", {"reserved": binding["roster"][0]["capture_id"]})
    if fault == "off-custody":
        binding["roster"] = [dict(row, path=str(f.output_root / "wrong.jpg")) for row in binding["roster"]]
    if fault == "revoked":
        f.registry["revoked_keys"] = ["leng-wei-heng-key"]
        f.policy["registry"] = f.pin("revoked", f.registry)
    scope = batch.RESEARCH_ACQUISITION if fault == "wrong-scope" else batch.RESEARCH_PREPARATION
    envelope, _ = f.signed(scope, binding, wrong_domain=fault == "wrong-domain", expired=fault == "expired", forged=fault == "forged")
    if fault == "bad-pin":
        envelope["sha256"] = "0"*64
    if fault == "absent":
        envelope["path"] = str(f.originals / "z.jpg")
    monkeypatch.setattr(batch, "_verified_research_file", lambda *a, **k: pytest.fail("Original was reached"))
    reasons = {"absent":"RESEARCH_CUSTODY_REFUSED", "bad-pin":"RESEARCH_METADATA_REFUSED",
               "wrong-host":"RESEARCH_HOST_OPERATOR_REFUSED", "wrong-operator":"RESEARCH_HOST_OPERATOR_REFUSED",
               "wrong-domain":"APPROVAL_SIGNATURE_REFUSED", "wrong-scope":"AUTHORIZATION_FORMAT_REFUSED",
               "order":"RESEARCH_ROSTER_ORDER_REFUSED", "duplicate":"RESEARCH_EXCLUDED_OR_DUPLICATE",
               "reserved":"RESEARCH_EXCLUDED_OR_DUPLICATE", "off-custody":"RESEARCH_CUSTODY_REFUSED",
               "revoked":"APPROVAL_KEY_REVOKED", "expired":"AUTHORIZATION_TIME_REFUSED",
               "forged":"APPROVAL_SIGNATURE_REFUSED"}
    with pytest.raises(batch.BatchRefusal, match=f"^{reasons[fault]}$"):
        batch._research_prepare(envelope, binding["output_directory"])
    assert not list(f.consumption.iterdir()) and not list(f.output_root.iterdir())


@pytest.mark.parametrize("fault", [None, "input-substitution", "isolation", "cancellation", "cleanup"])
def test_r03_separate_generated_acquisition_and_terminal_evidence(r03_grant, monkeypatch, fault):
    f = r03_grant
    preparation, prep_sha = f.signed(batch.RESEARCH_PREPARATION, f.binding)
    assert batch._research_prepare(preparation, f.binding["output_directory"]) == 0
    with pytest.raises(batch.BatchRefusal):
        batch._research_prepare(preparation, f.binding["output_directory"])
    derivative = Path(f.binding["output_directory"])
    args = SimpleNamespace(input=str(derivative/"research-input.json"), configuration="fixture-config",
                           detector="fixture-det", recognizer="fixture-rec", source_sha256="f"*64,
                           out=str(f.output_root/"acquisition"))
    input_pin = {"path":args.input, **bytes_pin(Path(args.input))}
    args.input_sha256 = input_pin["sha256"]
    binding = dict(f.binding, derivative_root=str(derivative), input_manifest=input_pin, output_directory=args.out,
                   preparation_authorization_sha256=prep_sha, overall_seconds=90, per_image_seconds=30)
    envelope, _ = f.signed(batch.RESEARCH_ACQUISITION, binding)
    dispatch = []
    def check(*_):
        if dispatch and fault in ("isolation","cancellation"):
            raise batch.BatchRefusal("OFFLINE_CONTROL_REFUSED" if fault=="isolation" else "CANCELLED")
    monkeypatch.setattr(batch, "_research_observation", check)
    def provider(*_):
        assert (f.consumption/"gen-ocr.consumed.json").exists()
        def generated(request, _):
            dispatch.append(request.presentation.receipt_id)
            if fault == "cleanup":
                raise backend.LocalImageProcessingRefusal("NATIVE_TEARDOWN_UNCONFIRMED")
            return backend.RetainedLocalImageRecognitionV0(request, request.image_sha256, 12, 10,
                {"rec_texts": ["fixture"], "rec_scores":[0.9], "rec_polys":[[[0,0],[8,0],[8,5]]]})
        return generated
    monkeypatch.setattr(batch, "_provider", provider)
    if fault == "input-substitution":
        (f.originals/"z.jpg").write_bytes(b"fixture changed")
    assert batch._research_acquisition(args, envelope) == (0 if fault is None else 2)
    rows = [json.loads(line) for line in (Path(args.out)/"recognition.jsonl").read_bytes().splitlines()]
    assert [row["image_id"] for row in rows] == ["z","a"]
    assert [row["status"] for row in rows] == (["COMPLETED"]*2 if fault is None else ["FAILED","NOT_RUN"])
    assert (f.consumption/"gen-ocr.consumed.json").exists()
    monkeypatch.setattr(batch, "_research_observation", lambda *_: None)
    args.out = str(f.output_root/"forbidden-replay")
    replay, _ = f.signed(batch.RESEARCH_ACQUISITION, dict(binding, output_directory=args.out))
    with pytest.raises(batch.BatchRefusal, match="^AUTHORIZATION_ALREADY_CONSUMED$"):
        batch._research_acquisition(args, replay)
    assert not Path(args.out).exists()


_A02_GOLDEN_BGR8_SHA256 = "80998cdfb5c687e65dbee4b94db705d43ddc904ecc6bfcb9a1811e9dd302f837"
_A02_INERT_WORKER = """
import hashlib, json, struct, sys
frame_header = struct.Struct(">II32s")
width, height, expected = frame_header.unpack(sys.stdin.buffer.read(frame_header.size))
raw = sys.stdin.buffer.read()
actual = hashlib.sha256(raw).digest()
assert (width, height, len(raw)) == (5, 5, 75)
assert actual == expected
assert actual.hex() == "80998cdfb5c687e65dbee4b94db705d43ddc904ecc6bfcb9a1811e9dd302f837"
print(json.dumps({"bgr8_sha256": actual.hex(), "payload": {
    "rec_texts": [], "rec_scores": [], "rec_polys": []
}}), flush=True)
"""


def _a02_png_record():
    from io import BytesIO

    pixels = [(31*x + 9*y, 72, 255 if (x,y) == (2,2) else 36*y + 7*x)
              for y in range(5) for x in range(5)]
    stream = BytesIO()
    with Image.new("RGB", (5, 5)) as sample:
        sample.putdata(pixels)
        sample.save(stream, format="PNG")
    raw = stream.getvalue()
    row = {"image_id": "golden-raster", "capture_id": "generated-capture",
           "format": "PNG", "sha256": sha256(raw).hexdigest()}
    return raw, row, pixels


def _a02_bound_provider(record, tmp_path):
    environment = {"configuration": {"path": "unused"}, "models": {
        role: {"installed_directory": "unused"} for role in ("detector", "recognizer")
    }}
    return batch._provider(environment, tmp_path, {
        "processing_profile_reference": batch.RESEARCH_PROFILE, "images": [record]
    })


def test_a02_primary_golden_and_inert_worker_identity(tmp_path, monkeypatch):
    from pipeline import native_local_image_provider_v0 as native

    raw, row, pixels = _a02_png_record()
    white, white_record = batch._prepare_research_raster(raw, row, context(), profile="white-bgr8-v0")
    expected_white = sha256(bytes(channel for pixel in pixels for channel in reversed(pixel))).hexdigest()
    assert white_record["bgr8"]["sha256"] == expected_white
    calls = []
    original_enhancement = native._enhanced_bgr8

    def count_enhancement(*args):
        calls.append(args[0].size)
        return original_enhancement(*args)

    monkeypatch.setattr(native, "_enhanced_bgr8", count_enhancement)
    png, record = batch._prepare_research_raster(raw, row, context(), profile=batch.RESEARCH_PROFILE)
    assert png == white and record["processed_png"] == white_record["processed_png"]
    assert record["geometry"] == white_record["geometry"]
    assert record["bgr8"] == {"sha256": _A02_GOLDEN_BGR8_SHA256, "width": 5, "height": 5, "byte_length": 75}
    assert calls == [(5, 5)]
    request = batch._research_png_request(row["image_id"], png, sha256(png).hexdigest(), batch.RESEARCH_PROFILE)
    assert calls == [(5, 5)]
    monkeypatch.setattr(conventional, "_BOOT", _A02_INERT_WORKER)
    provider = _a02_bound_provider(record, tmp_path)
    assert batch._recognition(provider, request, record, context()) == {
        "rec_texts": (), "rec_scores": (), "rec_polys": ()
    }
    assert calls == [(5, 5), (5, 5)]
    assert not tuple(tmp_path.iterdir())
    write_json(tmp_path / "a02-raster-evidence.json", {
        "profile": batch.RESEARCH_PROFILE, "record": record, "white_bgr8_sha256": expected_white,
        "worker_bgr8_sha256": _A02_GOLDEN_BGR8_SHA256, "enhancement_sizes": calls,
    })


def test_a02_combines_existing_fallback_with_enhancement_once(monkeypatch):
    from io import BytesIO
    from random import Random
    from pipeline import native_local_image_provider_v0 as native

    rgb = Random(832).randbytes(1801 * 1300 * 3)
    data = BytesIO()
    with Image.frombytes("RGB", (1801, 1300), rgb) as image:
        image.save(data, format="PNG")
    raw = data.getvalue()
    row = {"image_id": "fallback", "capture_id": "generated", "format": "PNG", "sha256": sha256(raw).hexdigest()}
    white, first = batch._prepare_research_raster(raw, row, context(), profile="white-bgr8-v0")
    calls = []
    enhance = native._enhanced_bgr8

    def record_resize(image, request_context):
        calls.append(image.size)
        return enhance(image, request_context)

    monkeypatch.setattr(native, "_enhanced_bgr8", record_resize)
    processed, second = batch._prepare_research_raster(raw, row, context(), profile=batch.RESEARCH_PROFILE)
    assert first["geometry"] == second["geometry"] and first["processed_png"] == second["processed_png"]
    dimensions = second["geometry"]["resize_dimensions"]
    assert [max(size) for size in dimensions] == [1600, 1200]
    assert calls == [tuple(dimensions[1])]
    assert white == processed and first["bgr8"]["sha256"] != second["bgr8"]["sha256"]


@pytest.mark.parametrize("wrong", ["white-profile", "png-digest", "bgr8-digest", "length"])
def test_a02_refuses_wrong_frame_before_worker(tmp_path, monkeypatch, wrong):
    raw, row, _ = _a02_png_record()
    png, record = batch._prepare_research_raster(raw, row, context(), profile=batch.RESEARCH_PROFILE)
    profile = "white-bgr8-v0" if wrong == "white-profile" else batch.RESEARCH_PROFILE
    if wrong == "png-digest":
        record["processed_png"]["sha256"] = "a" * 64
    elif wrong == "bgr8-digest":
        record["bgr8"]["sha256"] = "a" * 64
    elif wrong == "length":
        record["bgr8"]["byte_length"] += 3
    request = batch._research_png_request(row["image_id"], png, sha256(png).hexdigest(), profile)

    def forbidden(*args):
        pytest.fail("Incorrect frame was sent to worker")

    monkeypatch.setattr(conventional.SubprocessOcrProvider, "_run", forbidden)
    with pytest.raises(batch.BatchRefusal, match="^OCR_SOURCE_BINDING_MISMATCH$"):
        batch._recognition(_a02_bound_provider(record, tmp_path), request, record, context())
    assert not tuple(tmp_path.iterdir())


def test_a02_requires_signed_primary_profile_at_both_stages(r03_grant, monkeypatch):
    f = r03_grant

    def forbidden(*args):
        pytest.fail("Incorrectly authorized physical data access")

    monkeypatch.setattr(batch, "_verified_research_file", forbidden)
    target = f.binding["output_directory"]
    prep, _ = f.signed(batch.RESEARCH_PREPARATION, dict(f.binding, profile="white-bgr8-v0"))
    with pytest.raises(batch.BatchRefusal, match="^RESEARCH_PROFILE_REFUSED$"):
        batch._research_prepare(prep, target)
    acquisition, _ = f.signed(batch.RESEARCH_ACQUISITION, dict(
        f.binding, profile="white-bgr8-v0", derivative_root=str(f.output_root / "generated"),
        input_manifest={}, preparation_authorization_sha256="a" * 64, overall_seconds=90, per_image_seconds=30))
    with pytest.raises(batch.BatchRefusal, match="^RESEARCH_PROFILE_REFUSED$"):
        batch._research_acquisition(SimpleNamespace(out=target), acquisition)
    assert not tuple(f.consumption.iterdir())
    assert not Path(target).exists()


def test_a02_refuses_changed_preparation_profile_before_acquisition_consumption(r03_grant):
    f = r03_grant
    preparation, prep_sha = f.signed(batch.RESEARCH_PREPARATION, f.binding)
    assert batch._research_prepare(preparation, f.binding["output_directory"]) == 0
    derivative = Path(f.binding["output_directory"])
    input_path = derivative / "research-input.json"
    published = json.loads(input_path.read_bytes())
    assert published["processing_profile_reference"] == "median-stretch-bgr8-v1"
    published["processing_profile_reference"] = "white-bgr8-v0"
    input_sha = write_json(input_path, published)
    args = SimpleNamespace(input=str(input_path), input_sha256=input_sha, configuration="fixture-config",
                           detector="fixture-det", recognizer="fixture-rec", source_sha256="f"*64,
                           out=str(f.output_root / "acquisition"))
    envelope, _ = f.signed(batch.RESEARCH_ACQUISITION, dict(
        f.binding, derivative_root=str(derivative), input_manifest={"path": str(input_path), **bytes_pin(input_path)},
        output_directory=args.out, preparation_authorization_sha256=prep_sha, overall_seconds=90, per_image_seconds=30))
    with pytest.raises(batch.BatchRefusal, match="^RESEARCH_PREPARATION_BINDING_REFUSED$"):
        batch._research_acquisition(args, envelope)
    assert {entry.name for entry in f.consumption.iterdir()} == {"gen-prep.consumed.json"}
    assert not Path(args.out).exists()

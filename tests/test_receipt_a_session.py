"""Receipt A launcher coverage using only generated fixture inputs."""
from dataclasses import asdict
from hashlib import sha256
from io import BytesIO
import json
from time import time
from types import SimpleNamespace

from PIL import Image
import pytest

from pipeline.subprocess_ocr_provider import SubprocessOcrProvider
from scripts import receipt_a_evaluation, receipt_a_session as launch
from tests.test_backend_local_image_receipt_v0 import _GENERATED_PNG, _payload


@pytest.fixture
def session_setup(monkeypatch, tmp_path):
    monkeypatch.setattr(launch, "PRIVATE", tmp_path)
    monkeypatch.setattr(launch, "_offline_sample", lambda deadline: True)
    profile = {"minimum_work_ns": 65_000_000_000, "teardown_reserve_ns": 20_000_000_000}
    now = int(time())
    return now, now + 900, {"sha256": "1" * 64}, profile


def test_bound_session_and_invalid_control(monkeypatch, session_setup):
    directory, digest, session, offline = launch.activate(*session_setup)
    manifest = (directory / "session.json").read_bytes()
    assert sha256(manifest).hexdigest() == digest
    assert json.loads(manifest)["approval_brief_sha256"] == launch.APPROVAL_SHA256
    assert session.controls_valid()
    with pytest.raises(FileExistsError):
        launch.activate(*session_setup)
    (directory / "controls.json").write_bytes(b"{}")
    assert not session.controls_valid()
    monkeypatch.setattr(launch, "_offline_sample", lambda deadline: False)
    assert offline.unavailable(force=True)


def test_offline_refusal_and_expiry_do_not_create_session(monkeypatch, session_setup):
    now, _, pin, profile = session_setup
    with pytest.raises(ValueError, match="attestation"):
        launch.activate(now - 1000, now - 1, pin, profile)
    monkeypatch.setattr(launch, "_offline_sample", lambda deadline: False)
    with pytest.raises(ValueError, match="offline"):
        launch.activate(*session_setup)
    assert not tuple(launch.PRIVATE.iterdir())


def test_missing_session_wrong_input_and_wrong_request_refuse(monkeypatch, session_setup, tmp_path):
    with pytest.raises(ValueError, match="active offline session"):
        launch.prepare_receipt(None)
    original = tmp_path / "input.jpg"
    original.write_bytes(b"wrong input")
    monkeypatch.setattr(launch, "ORIGINAL", original)
    _, _, session, _ = launch.activate(*session_setup)
    with pytest.raises(ValueError, match="original digest"):
        launch.prepare_receipt(session)
    provider = launch.scoped_provider(lambda *_: pytest.fail("provider called"), "0" * 64, "req-a", "img-a", {})
    request = SimpleNamespace(presentation=SimpleNamespace(request_id="req-a", image_id="img-other"))
    with pytest.raises(launch.backend.t10.LocalImageProcessingRefusal, match="OCR_SOURCE_BINDING_MISMATCH"):
        provider(request, None)


def test_static_rejects_wrong_checked_digest_and_source_tampering(monkeypatch, tmp_path):
    launch.verify_static()
    with pytest.raises(ValueError, match="checked identity"):
        launch.verify_static("0" * 64)
    pins = json.loads(launch.STATIC_PINS.read_bytes())
    next(pin for pin in pins["reviewed_pins"] if pin["path"] == "pipeline/subprocess_ocr_provider.py")["sha256"] = "0" * 64
    altered = tmp_path / "altered.json"
    altered.write_text(json.dumps(pins), encoding="utf-8")
    monkeypatch.setattr(launch, "STATIC_PINS", altered)
    with pytest.raises(launch.backend.t13.HostError, match="identity refused"):
        launch.verify_static()


def test_offline_command_path_uses_conventional_provider_and_retains_review(monkeypatch, session_setup, tmp_path):
    original = tmp_path / "input.jpg"
    with Image.open(BytesIO(_GENERATED_PNG)) as fixture:
        fixture.convert("RGB").save(original)
    monkeypatch.setattr(launch, "ORIGINAL", original)
    monkeypatch.setattr(launch, "RECEIPT_SHA256", sha256(original.read_bytes()).hexdigest())
    directory, digest, session, offline = launch.activate(*session_setup)
    configured = launch.serve_local_ocr.configured_backend
    calls = []

    def provider_with_fixture(**options):
        provider, method = configured(**options)
        assert type(provider) is SubprocessOcrProvider and provider._scratch_dir == directory / "scratch"

        def recognize(frame, context, workspace):
            calls.append(workspace)
            raw = _payload("PANTRYPROOF TEST MART", split=True)
            return {"bgr8_sha256": frame.binding.bgr8_sha256, "payload": raw}

        monkeypatch.setattr(provider, "_run", recognize)
        return provider, method

    monkeypatch.setattr(launch.serve_local_ocr, "configured_backend", provider_with_fixture)
    assert launch.execute(directory, digest, session, offline) == 0
    assert len(calls) == 1
    assert not (directory / "scratch").exists() and not session.is_active()
    read = lambda name: json.loads((directory / name).read_bytes())
    assert read("outcome.json")["scratch_absent"]
    assert read("receipt-review-v1.json")["review"]["methodReadiness"] == "NOT_READY"
    assert read("ocr.json")["source_sha256"] == read("methods.json")["source_sha256"]
    assert all(read("methods.json")["methods"].values())
    assert read("evaluation.json")["reason"] == "INDEPENDENT_RECEIPT_A_REFERENCE_PACKET_ABSENT"


def test_pending_proposed_and_undetected_reference_row(session_setup, tmp_path):
    from evaluation.research_metrics_v0 import Match
    from pipeline.layout_b2 import extract_b2
    from tests.test_baseline_b3 import BaselineB3Tests
    from test_research_execution_v1 import RULES, reference

    fixture = BaselineB3Tests()
    source = fixture.b2_result(fixture.simple_tokens()).receipt_output.source_evidence
    _, _, session, _ = launch.activate(*session_setup)
    path = tmp_path / "receipt-a-reference.json"
    launch.write_json(path, dict(
        capture_id=launch.RECEIPT_ID, original_sha256=launch.RECEIPT_SHA256, source="INDEPENDENT_IMAGE",
        reference=reference(launch.RECEIPT_ID, ("MILK", "RICE")), comparison_rules=asdict(RULES),
        matcher_threshold="0",
    ))
    results = dict(B1=None, B2=extract_b2(source), B3=None, PROPOSED=SimpleNamespace(
        state=SimpleNamespace(value="NOT_READY")))
    result = receipt_a_evaluation.evaluate_development(
        path, launch.RECEIPT_ID, launch.RECEIPT_SHA256, launch.source_digest(source), results, session)
    assert result["status"] == "DEVELOPMENT_COMPARISON"
    assert result["methods"]["PROPOSED"] == {"status": "NOT_READY"}
    b2 = result["methods"]["B2"]
    assert b2["rows"].reference_only
    assert sum(field.match is Match.MISSED_REFERENCE for field in b2["fields"]) >= 4

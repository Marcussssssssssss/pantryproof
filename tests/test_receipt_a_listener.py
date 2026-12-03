"""Generated-only coverage of the M4 listener gate and lifecycle."""

from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPResponse
import json
from socket import socketpair
from threading import Event, Thread
from time import monotonic_ns, time
from types import SimpleNamespace

import pytest

from pipeline.subprocess_ocr_provider import SubprocessOcrProvider
from scripts import receipt_a_listener as listener
from tests import test_real_receipt_http_service_v1 as memory_http
from tests.test_backend_local_image_receipt_v0 import _GENERATED_PNG, _payload
from tests.test_real_receipt_http_service_v1 import _png


http = listener.http
TOKEN = b"a" * 64
SOURCE = b"generated source fixture"
REQUEST_ID = "selected-request-00000000-0000-4000-8000-000000000001"
IMAGE_ID = "selected-image-00000000-0000-4000-8000-000000000002"


def utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture(autouse=True)
def prevent_real_listener_or_credential(monkeypatch):
    monkeypatch.setattr(http.TCPServer, "server_bind", lambda *_: pytest.fail("Real listener attempted"))
    monkeypatch.setattr(listener, "provision_credential", lambda *_: pytest.fail("Real credential attempted"))


@pytest.fixture
def scope(monkeypatch, tmp_path):
    return _generated_scope(monkeypatch, tmp_path)


def _generated_scope(monkeypatch, tmp_path, png=_GENERATED_PNG):
    original = tmp_path / "generated.source"
    original.write_bytes(SOURCE)
    monkeypatch.setattr(listener.receipt_a, "ORIGINAL", original)
    monkeypatch.setattr(listener.receipt_a, "RECEIPT_SHA256", sha256(SOURCE).hexdigest())
    monkeypatch.setattr(listener.receipt_a, "PRIVATE", tmp_path)
    monkeypatch.setattr(listener.receipt_a, "_offline_sample", lambda _: True)
    profile = {"minimum_work_ns": 65_000_000_000, "teardown_reserve_ns": 20_000_000_000}
    pin_path = tmp_path / "pins.json"
    pins = listener.receipt_a.file_pin(pin_path, listener.receipt_a.write_json(pin_path, {}))
    binding_path = tmp_path / "binding.json"
    listener.receipt_a.write_json(binding_path, dict(
        mode=listener.TRANSFORM, source_sha256=listener.receipt_a.RECEIPT_SHA256,
        png_sha256=sha256(png).hexdigest(), width=400, height=200,
        apk_sha256="4" * 64, device_fingerprint="generated/device",
    ))
    prepared_pin, auth_pin = listener.prepare(pins["sha256"], "emulator", binding_path, int(time()) + 1200)
    prepared = listener.decode(listener.Path(prepared_pin["path"]).read_bytes())
    now = int(time())
    decisions = [
        dict(owner=owner, decision="APPROVED", authorization_sha256=auth_pin["sha256"],
             decided_at_utc=utc(now), evidence_reference="generated-evidence")
        for owner in sorted(listener.OWNERS)
    ]
    decision_path = tmp_path / "decisions.json"
    decision_pin = listener.receipt_a.file_pin(decision_path, listener.receipt_a.write_json(decision_path, decisions))
    return SimpleNamespace(
        now=now, prepared=prepared, decisions=decisions, prepared_pin=prepared_pin, auth_pin=auth_pin,
        pins=pins, profile=profile, decision_pin=decision_pin, binding=binding_path,
        activate=lambda: listener.activate(now, now + 900, profile, pins, auth_pin, decision_pin, prepared, prepared_pin),
        run_args=["run", utc(now), utc(now + 900), pins["sha256"], auth_pin["path"], auth_pin["sha256"],
                  str(decision_path), decision_pin["sha256"], "fixture-pwsh", "--physical-disconnection-confirmed"],
    )


def _exchange(service, *, token=TOKEN, png=_GENERATED_PNG, schema=http.REVIEW_SCHEMA,
              host="10.0.2.2", request_id=REQUEST_ID, image_id=IMAGE_ID):
    headers = [
        f"POST {http.ROUTE} HTTP/1.1", f"Host: {host}:8765", "Content-Type: image/png",
        f"Content-Length: {len(png)}", f"X-Request-Id: {request_id}", f"X-Image-Id: {image_id}",
        f"X-Response-Schema: {schema}", "Connection: close",
    ]
    if token is not None:
        headers.append(f"Authorization: Bearer {token.decode('ascii')}")
    client, server = socketpair()

    def handle():
        with server:
            service.handle_connection(server, port=8765)

    worker = Thread(target=handle, daemon=True)
    with client:
        worker.start()
        client.settimeout(5)
        client.sendall(("\r\n".join(headers) + "\r\n\r\n").encode("ascii") + png)
        with HTTPResponse(client) as response:
            response.begin()
            result = response.status, response.read()
    worker.join(5)
    assert not worker.is_alive()
    return result


def test_owner_decisions_and_transform_must_match(scope):
    prepared, decisions = scope.prepared, scope.decisions
    verify = listener.verify_decisions
    verify(decisions, scope.auth_pin["sha256"], scope.now)
    for bad in ([], decisions[:1], [dict(decisions[0], authorization_sha256="7" * 64), decisions[1]]):
        with pytest.raises(ValueError, match="OWNER_DECISIONS"):
            verify(bad, scope.auth_pin["sha256"], scope.now)
    invalid = dict(prepared, transform=dict(prepared["transform"], png_sha256=None))
    with pytest.raises(ValueError, match="TRANSFORMATION"):
        listener.verify_prepared(invalid, scope.pins["sha256"])
    with pytest.raises(ValueError, match="SCOPE"):
        listener.verify_prepared(dict(prepared, bind="0.0.0.0:8765"), scope.pins["sha256"])
    invalid_controls = dict(prepared, controls=dict(prepared["controls"], physical_disconnection_required=False))
    with pytest.raises(ValueError, match="SCOPE"):
        listener.verify_prepared(invalid_controls, scope.pins["sha256"])


@pytest.fixture
def fixture_cli(scope, monkeypatch):
    def verified_pins(sha):
        listener.read_pinned(listener.Path(scope.pins["path"]), sha, 131072)
        return scope.profile, scope.pins

    monkeypatch.setattr(listener, "verify_pins", verified_pins)
    return scope


def test_prepare_freezes_policy_and_authorization_before_approvals_or_offline(fixture_cli, monkeypatch, tmp_path):
    scope = fixture_cli
    existing = set(tmp_path.iterdir())
    monkeypatch.setattr(listener.receipt_a, "ORIGINAL", tmp_path / "nonexistent-original")
    monkeypatch.setattr(listener.receipt_a, "_offline_sample", lambda _: pytest.fail("Host observation attempted"))
    assert listener.main(["prepare", scope.pins["sha256"], "emulator", str(scope.binding), utc(scope.now + 1200)]) == 0
    created = set(tmp_path.iterdir()) - existing
    assert len(created) == 2
    authorization_path, = (path for path in created if path.name.endswith(".authorization.json"))
    authorization = json.loads(authorization_path.read_bytes())
    prepared_path = listener.Path(authorization["prepared"]["path"])
    assert prepared_path in created
    assert sha256(prepared_path.read_bytes()).hexdigest() == authorization["prepared"]["sha256"]
    prepared = json.loads(prepared_path.read_bytes())
    assert prepared["session_id"] == authorization["session_id"]
    assert prepared["controls"]["physical_disconnection_required"] is True
    assert "decisions" not in prepared and "physical_disconnection_confirmed_unix_s" not in prepared


@pytest.mark.parametrize("failure,expected", [
    ("missing_approval", "OWNER_DECISIONS"), ("different_approval_hash", "OWNER_DECISIONS"),
    ("changed_authorization", "DIGEST"), ("changed_preparation", "DIGEST"), ("changed_pins", "DIGEST"),
    ("expired_authorization", "AUTHORIZATION_EXPIRED"), ("missing_offline_confirmation", "PHYSICAL_ATTESTATION_REQUIRED"),
    ("invalid_offline_confirmation", "ATTESTATION_EXPIRED"), ("observed_online", "OFFLINE_CONTROL_REFUSED"),
    ("session_creation_failed", "SESSION_ACTIVATION"),
])
def test_failed_cli_checks_do_not_reach_listener(fixture_cli, monkeypatch, capsys, failure, expected):
    scope = fixture_cli
    args = scope.run_args.copy()
    monkeypatch.setattr(listener, "run_listener", lambda *_: pytest.fail("Listener reached"))
    if failure in {"missing_approval", "different_approval_hash"}:
        rows = scope.decisions[:1] if failure == "missing_approval" else [
            scope.decisions[0], dict(scope.decisions[1], authorization_sha256="7" * 64),
        ]
        raw = json.dumps(rows).encode()
        listener.Path(scope.decision_pin["path"]).write_bytes(raw)
        args[7] = sha256(raw).hexdigest()
    elif failure in {"changed_authorization", "changed_preparation", "changed_pins"}:
        path = listener.Path({"changed_authorization": scope.auth_pin, "changed_preparation": scope.prepared_pin,
                              "changed_pins": scope.pins}[failure]["path"])
        path.write_bytes(path.read_bytes() + b"\n")
    elif failure == "expired_authorization":
        monkeypatch.setattr(listener, "time", lambda: scope.prepared["authorization_expires_unix_s"] + 1)
    elif failure == "missing_offline_confirmation":
        args.remove("--physical-disconnection-confirmed")
    elif failure == "invalid_offline_confirmation":
        args[1] = utc(scope.now + 60)
    elif failure == "observed_online":
        monkeypatch.setattr(listener.receipt_a, "_offline_sample", lambda _: False)
    else:
        def fail_session(_):
            raise OSError("generated creation failure")

        monkeypatch.setattr(listener.receipt_a, "PrototypeSessionV1", fail_session)
    assert listener.main(args) == 2
    assert expected in capsys.readouterr().err


@pytest.mark.parametrize("when", ["before credential", "during credential"])
def test_changed_runtime_controls_refuse_before_bind(scope, monkeypatch, when):
    directory, identity, session, offline, changed = scope.activate()
    controls = directory / "controls.json"
    if when == "before credential":
        controls.write_bytes(b"{}")

    def credential(_):
        assert when == "during credential"
        controls.write_bytes(b"{}")
        return TOKEN

    monkeypatch.setattr(listener.serve_local_ocr, "configured_backend",
                        lambda **_: (SimpleNamespace(_quarantined=False), None))
    monkeypatch.setattr(http, "serve_bounded", lambda *_a, **_kw: pytest.fail("Listener reached"))
    with pytest.raises(ValueError, match="NO_LONGER_PERMITS"):
        listener.run_listener(directory, identity, session, offline, changed, scope.prepared, credential)
    report = json.loads((directory / "outcome.json").read_bytes())
    assert report["session_revoked"] and report["scratch_absent"] and not report["listener_started"]


def test_authorized_cli_creates_runtime_session_before_credential_and_bind(fixture_cli, monkeypatch, tmp_path):
    scope = fixture_cli
    directory = tmp_path / f"m4-receipt-a-{scope.prepared['session_id']}"
    events = []

    def sample(_):
        events.append("offline")
        return True

    def credential(session, _shell):
        assert session.controls_valid()
        manifest = json.loads((directory / "session.json").read_bytes())
        assert manifest["prepared"] == scope.prepared_pin
        assert manifest["authorization"] == scope.auth_pin and manifest["decisions"] == scope.decision_pin
        assert sha256((directory / "controls.json").read_bytes()).hexdigest() == manifest["controls"]["sha256"]
        events.append("fixture credential")
        return TOKEN

    def serve(_service, *, active, revoke, on_bound):
        assert active()
        events.append("mock bind")
        on_bound(("127.0.0.1", 8765))
        revoke()
        return "OPERATOR_STOP"

    monkeypatch.setattr(listener.receipt_a, "_offline_sample", sample)
    monkeypatch.setattr(listener, "provision_credential", credential)
    monkeypatch.setattr(http, "serve_bounded", serve)
    monkeypatch.setattr(listener.serve_local_ocr, "configured_backend",
                        lambda **_: (SimpleNamespace(_quarantined=False), None))
    assert listener.main(scope.run_args) == 0
    assert events.index("offline") < events.index("fixture credential") < events.index("mock bind")
    report = json.loads((directory / "outcome.json").read_bytes())
    assert report["session_revoked"] and report["scratch_absent"] and report["listener_closed"]
    assert TOKEN not in (directory / "outcome.json").read_bytes()


def test_expired_offline_and_wrong_original_refuse(scope, monkeypatch):
    with pytest.raises(ValueError, match="EXPIRED"):
        listener.activate(scope.now - 900, scope.now - 1, {}, {}, {}, {}, scope.prepared, scope.prepared_pin)
    monkeypatch.setattr(listener.receipt_a, "_offline_sample", lambda _: False)
    with pytest.raises(ValueError, match="OFFLINE"):
        scope.activate()
    monkeypatch.setattr(listener.receipt_a, "_offline_sample", lambda _: True)
    listener.receipt_a.ORIGINAL.write_bytes(b"wrong source")
    with pytest.raises(ValueError, match="DIGEST"):
        scope.activate()


def test_activation_pins_evidence_and_consumes_one_authorization(scope):
    directory, digest, session, offline, changed = scope.activate()
    raw = (directory / "session.json").read_bytes()
    assert sha256(raw).hexdigest() == digest
    manifest = json.loads(raw)
    assert manifest["prepared"] == scope.prepared_pin and manifest["session_id"] == scope.prepared["session_id"]
    assert manifest["authorization"] == scope.auth_pin and manifest["decisions"] == scope.decision_pin
    assert sha256((directory / "controls.json").read_bytes()).hexdigest() == manifest["controls"]["sha256"]
    session.observe_runtime(offline.unavailable, changed)
    assert session.controls_valid()
    with pytest.raises(FileExistsError):
        scope.activate()
    (directory / "session.json").write_bytes(b"{}")
    assert not session.controls_valid()


def test_wrong_source_and_runtime_pins_refuse(monkeypatch, tmp_path):
    pins = listener.PINS.read_bytes()
    with pytest.raises(ValueError, match="DIGEST"):
        listener.verify_pins("0" * 64)
    with pytest.raises(ValueError, match="RUNTIME_IDENTITY"):
        monkeypatch.setattr(listener.sys, "platform", "unapproved")
        listener.verify_pins(sha256(pins).hexdigest())
    manifest = json.loads(pins)
    manifest["source_pins"] = [pin for pin in manifest["source_pins"] if pin["path"] != "scripts/receipt_a_listener.py"]
    path = tmp_path / "pins.json"
    raw = json.dumps(manifest).encode()
    path.write_bytes(raw)
    monkeypatch.setattr(listener, "PINS", path)
    monkeypatch.setattr(listener, "verify_runtime", lambda _: None)
    with pytest.raises(ValueError, match="PIN_SET"):
        listener.verify_pins(sha256(raw).hexdigest())


def test_authentication_negotiation_and_image_scope_before_real_review(scope, monkeypatch, tmp_path):
    _, _, session, offline, changed = scope.activate()
    session.observe_runtime(offline.unavailable, changed)
    admission = listener.ReceiptAdmission(scope.prepared["transform"])
    draft = json.loads(listener.serve_local_ocr._SETTINGS.read_bytes())
    method = listener.backend._load_proposed_method(draft["receipt_method"])
    provider = SubprocessOcrProvider("fixture", "fixture", "fixture", scratch_dir=tmp_path)
    calls = []

    def recognize(frame, _, workspace):
        path = tmp_path / workspace
        (path / "generated.txt").write_text("generated fixture", encoding="ascii")
        calls.append((path, frame.binding.encoded_sha256))
        return dict(bgr8_sha256=frame.binding.bgr8_sha256, payload=_payload("PANTRYPROOF TEST MART", split=True))

    monkeypatch.setattr(provider, "_run", recognize)
    with listener.serve_local_ocr.receipt_service(provider, method, TOKEN, session=session,
                                                   request_admission=admission, allowed_host="10.0.2.2") as service:
        assert _exchange(service, token=None)[0] == 401
        assert _exchange(service, token=b"b" * 64)[0] == 401
        assert _exchange(service, host="192.0.2.1")[0] == 400
        assert _exchange(service, host="127.0.0.1")[0] == 400
        assert _exchange(service, schema="different-v1")[0] == 406
        assert _exchange(service, schema=http.PRESENTATION_SCHEMA)[0] == 406
        assert _exchange(service, png=_png((100, 100)))[0] == 403
        assert _exchange(service, image_id="unrelated-image")[0] == 403
        assert not calls and admission.binding is None
        status, body = _exchange(service, host="10.0.2.2")
        assert status == 200
        decoded = http.decode_and_validate_receipt_review_v1(
            body, expected_request_id=REQUEST_ID, expected_image_id=IMAGE_ID,
            consumer_mode="LIVE", expected_image_width=400, expected_image_height=200,
        )
        assert decoded.presentation.source.type == "LOCAL_IMAGE"
        assert calls[0][1] == admission.digest
        assert json.loads(body)["review"]["methodReadiness"] == "NOT_READY"
        assert _exchange(service)[0] == 409
        assert _exchange(service, request_id=REQUEST_ID[:-1] + "3")[0] == 409
    assert len(calls) == 1 and not calls[0][0].exists()


@pytest.mark.parametrize("reason", ["expired", "offline"])
def test_expiry_or_offline_loss_refuses_requests(scope, monkeypatch, reason):
    _, _, session, offline, changed = scope.activate()
    session.observe_runtime(offline.unavailable, changed)
    if reason == "expired":
        session.deadline_ns = monotonic_ns() - 1
    else:
        monkeypatch.setattr(listener.receipt_a, "_offline_sample", lambda _: False)
        offline.unavailable(force=True)
    service = http.ReceiptHttpService(TOKEN, processor=lambda *_: pytest.fail("processor called"),
                                      review_enabled=True, session=session)
    assert _exchange(service)[0] == 503
    assert not session.is_active()


def test_bounded_listener_uses_fixed_ipv4_address_without_opening_a_socket(monkeypatch):
    addresses = []

    def bind(self, address, _handler):
        self.server_address = address
        addresses.append(address)

    monkeypatch.setattr(http.TCPServer, "__init__", bind)
    server = http._DevelopmentServer(http.DEFAULT_PORT, None, active=lambda: False)
    assert addresses == [("127.0.0.1", 8765)]
    assert not server.verify_request(None, None)
    with pytest.raises(ValueError, match="loopback"):
        http.ReceiptHttpService(TOKEN, allowed_host="0.0.0.0")
    with pytest.raises(TypeError):
        http._DevelopmentServer(http.DEFAULT_PORT, None, host="0.0.0.0")


@pytest.mark.parametrize("cause", ["expired", "offline", "operator"])
def test_listener_shutdown_revocation_and_drain(scope, monkeypatch, cause):
    directory, identity, session, offline, evidence_changed = scope.activate()
    closed, cleaned, worker_polled = Event(), Event(), Event()

    class FakeServer:
        def __init__(self, port, service, *, active):
            self.server_address = "127.0.0.1", port
            self.service = service

        def __enter__(self):
            return self

        def handle_request(self):
            # Simulate an in-flight processor owning the real drain lock.
            assert self.service._active.acquire(blocking=False)

            def worker():
                worker_polled.set()
                self.service._stopping.wait(3)
                cleaned.set()
                self.service._active.release()

            Thread(target=worker, daemon=True).start()
            assert worker_polled.wait(3)
            if cause == "offline":
                monkeypatch.setattr(listener.receipt_a, "_offline_sample", lambda _: False)
                offline.unavailable(force=True)
            elif cause == "operator":
                raise KeyboardInterrupt
            else:
                session.deadline_ns = monotonic_ns() - 1

        def __exit__(self, *_):
            closed.set()

    monkeypatch.setattr(http, "_DevelopmentServer", FakeServer)
    monkeypatch.setattr(listener.serve_local_ocr, "configured_backend",
                        lambda **_: (SimpleNamespace(_quarantined=False), None))
    result = listener.run_listener(directory, identity, session, offline, evidence_changed,
                                   scope.prepared, lambda _: TOKEN)
    assert result == (2 if cause == "offline" else 0)
    report = json.loads((directory / "outcome.json").read_bytes())
    assert closed.is_set() and cleaned.is_set()
    assert report["listener_closed"] and report["request_drained"] and report["session_revoked"]
    assert report["scratch_absent"] and not (directory / "scratch").exists()
    assert report["stop_reason"] == dict(expired="SESSION_EXPIRED", offline="SESSION_INACTIVE",
                                         operator="OPERATOR_STOP")[cause]
    assert TOKEN not in (directory / "outcome.json").read_bytes()


@pytest.fixture
def session_run(monkeypatch, tmp_path):
    """Exercise the production listener/report and HTTP handler without opening a socket."""
    def run(label, *, payload=None, failure=None, drive=None, png=_GENERATED_PNG):
        folder = tmp_path / label
        folder.mkdir()
        scope = _generated_scope(monkeypatch, folder, png)
        directory, identity, session, offline, changed = scope.activate()
        method = listener.backend._load_proposed_method(json.loads(listener.serve_local_ocr._SETTINGS.read_bytes())["receipt_method"])
        provider = SubprocessOcrProvider("fixture", "fixture", "fixture", scratch_dir=directory / "scratch")
        calls = []
        responses = []

        def recognize(frame, _, workspace):
            calls.append(frame.binding.attempt_id)
            if failure is not None:
                raise failure
            return {"bgr8_sha256": frame.binding.bgr8_sha256,
                    "payload": payload if payload is not None else _payload("PANTRYPROOF TEST MART", split=True)}

        def serve(service, *, active, revoke, on_bound):
            assert active()
            on_bound(("127.0.0.1", 8765))

            def send(**headers):
                change = {b"Authorization": b"Bearer " + TOKEN, b"X-Response-Schema": http.REVIEW_SCHEMA.encode(),
                          b"X-Request-Id": REQUEST_ID.encode(), b"X-Image-Id": IMAGE_ID.encode()}
                change.update({k.encode(): v for k, v in headers.items()})
                conn = memory_http._exchange(service, png, change=change)
                status = int(bytes(conn.output).split(b" ", 2)[1])
                responses.append(status)
                return status

            if drive is None:
                send()
            else:
                drive(service, send)
            revoke()
            return "OPERATOR_STOP"

        def ready(reads, writes, errors, timeout):
            return (reads if reads[0]._readable.wait(timeout) else (), writes, errors)

        monkeypatch.setattr(http, "select", ready)
        monkeypatch.setattr(provider, "_run", recognize)
        monkeypatch.setattr(listener.serve_local_ocr, "configured_backend", lambda **_: (provider, method))
        monkeypatch.setattr(http, "serve_bounded", serve)
        assert listener.run_listener(directory, identity, session, offline, changed, scope.prepared, lambda _: TOKEN) == 0
        report = json.loads((directory / "outcome.json").read_bytes())
        assert report["request_drained"] and report["session_revoked"] and report["scratch_absent"]
        return report, calls, responses
    return run


def test_m4_b01_successful_admitted_processing(session_run):
    report, calls, statuses = session_run("success")
    assert statuses == [200] and len(calls) == 1
    assert (report["request_id"], report["image_id"]) == (REQUEST_ID, IMAGE_ID)
    assert report["admitted_attempt_count"] == report["terminal_outcome_count"] == 1
    assert report["processor_observation_count"] == 1 and not report["processing_refused"]
    assert report["source_processing_status"] == "OCR_COMPLETED" and report["source_gate_decision"] == "SUFFICIENT"
    assert report["terminal_outcome"] == {"status": "RESULT_AVAILABLE", "failure_stage": None, "failure_code": None}


def test_m4_b01_preserves_technical_failure_reason_and_stage(session_run):
    for code, status in (("OCR_ENGINE_FAILURE", 200), ("OCR_SOURCE_BINDING_MISMATCH", 500),
                         ("PROCESSOR_UNAVAILABLE", 503), ("NATIVE_TEARDOWN_UNCONFIRMED", 500)):
        report, calls, statuses = session_run(code, failure=listener.backend.t10.LocalImageProcessingRefusal(code))
        assert statuses == [status] and len(calls) == 1
        assert report["terminal_outcome"] == {"status": "PROCESSING_FAILED", "failure_stage": "PRE_RESOLUTION",
                                             "failure_code": code}
        assert report["processing_refused"]
        assert "source_gate_decision" not in report
        if code == "OCR_ENGINE_FAILURE":
            assert report["processing_failure_stage"] == "OCR" and report["processing_failure_code"] == code
        else:
            assert report["provider_refusal_code"] == code


def test_m4_b01_distinguishes_completed_empty_and_insufficiency(session_run):
    for empty, data in ((True, {"rec_texts": []}),
                        (False, {"rec_texts": ["THANK YOU"], "rec_boxes": [[10, 5, 160, 15]]})):
        report, calls, statuses = session_run("empty" if empty else "insufficient", payload=data)
        assert statuses == [200] and len(calls) == 1
        assert report["source_processing_status"] == "OCR_COMPLETED"
        assert report["source_gate_decision"] == "INSUFFICIENT" and report["ocr_completed_empty"] is empty
        assert not report["processing_refused"] and report["ocr_evidence_available"]
        assert report["terminal_outcome"] == {"status": "SOURCE_EVIDENCE_INSUFFICIENT",
                                             "failure_stage": None, "failure_code": None}


def test_m4_b01_pre_admission_refusal_does_not_count_as_attempt(session_run):
    def refused(_, send):
        send(Authorization=b"Bearer wrong")
        send(**{"X-Image-Id": b"foreign"})
    report, calls, statuses = session_run("refused", drive=refused)
    assert statuses == [401, 403] and calls == []
    assert report["admitted_attempt_count"] == report["terminal_outcome_count"] == report["processor_observation_count"] == 0
    assert report["terminal_outcome"] is None and "request_id" not in report


def test_m4_b01_duplicate_request_does_not_reprocess(session_run):
    def duplicate(_, send):
        send()
        send()
    report, calls, statuses = session_run("duplicate", drive=duplicate)
    assert statuses == [200, 409] and len(calls) == 1
    assert report["admitted_attempt_count"] == report["terminal_outcome_count"] == 1


def test_m4_b01_preserves_proposed_not_ready(session_run):
    report, _, _ = session_run("unconfigured")
    assert report["proposed_readiness"] == "NOT_READY" and report["terminal_outcome"]["status"] == "RESULT_AVAILABLE"


def test_m4_b01_one_terminal_outcome_per_admitted_attempt(session_run, monkeypatch):
    def repeated(service, send):
        observer = service._terminal_observer
        def callbacks(outcome):
            from dataclasses import replace
            observer(replace(outcome, request_id="foreign"))
            observer(outcome)
            observer(outcome)
            observer(replace(outcome, status="PROCESSING_FAILED", cause=http.ProcessingCause.PROCESSOR_FAILURE))
        service._terminal_observer = callbacks
        send()

    report, calls, _ = session_run("repeated", drive=repeated)
    assert report["terminal_outcome_count"] == 1 and len(calls) == 1
    assert report["terminal_outcome"]["status"] == "RESULT_AVAILABLE"

    def missing(service, send):
        service._terminal_observer = None
        send()
    report, calls, _ = session_run("missing", drive=missing)
    assert report["admitted_attempt_count"] == report["processor_observation_count"] == len(calls) == 1
    assert report["terminal_outcome_count"] == 0 and report["terminal_outcome"] is None

    def startup_failure(service, send):
        def fail(_):
            raise RuntimeError("GENERATED_THREAD_START_DETAIL")
        with monkeypatch.context() as patch:
            patch.setattr(http.Thread, "start", fail)
            assert send() == 500
    report, calls, _ = session_run("startup", drive=startup_failure)
    assert report["admitted_attempt_count"] == report["terminal_outcome_count"] == 1
    assert report["processor_observation_count"] == 0 and calls == []
    assert report["terminal_outcome"]["failure_code"] == "PROCESSOR_FAILURE"


def test_m4_b01_diagnostics_are_privacy_safe(session_run, capsys):
    from struct import pack
    from zlib import crc32

    marker = b"Comment\x00PRIVATE_GENERATED_IMAGE_PAYLOAD"
    chunk = b"tEXt" + marker
    png = _GENERATED_PNG[:-12] + pack(">I", len(marker)) + chunk + pack(">I", crc32(chunk)) + _GENERATED_PNG[-12:]
    report, _, _ = session_run("private-text", png=png, payload=_payload("PRIVATE_GENERATED_RECOGNITION", split=True))
    failed, _, _ = session_run("private-error", failure=RuntimeError("PRIVATE_GENERATED_EXCEPTION"))
    captured = capsys.readouterr()
    evidence = (json.dumps([report, failed]) + captured.out + captured.err).encode()
    for secret in (b"PRIVATE_GENERATED_IMAGE_PAYLOAD", b"PRIVATE_GENERATED_RECOGNITION",
                   b"PRIVATE_GENERATED_EXCEPTION", TOKEN, b"Traceback", b"rec_texts"):
        assert secret not in evidence
    assert b"M4_RECEIPT_A_OUTCOME" in evidence and failed["terminal_outcome"]["failure_code"] == "OCR_ENGINE_FAILURE"


def test_m4_b01_backend_success_does_not_claim_inventory_commitment(session_run):
    report, _, _ = session_run("backend-only")
    assert report["terminal_outcome"]["status"] == "RESULT_AVAILABLE"
    assert set(report) <= {"session_sha256", "status", "listener_started", "listener_closed", "request_drained",
                          "stop_reason", "offline_at_shutdown", "session_revoked", "request_id", "image_id",
                          "scratch_absent", "provider_quarantined", "ocr_evidence_available", "processing_refused",
                          "source_processing_status", "source_gate_decision", "proposed_readiness",
                          "ocr_completed_empty", "provider_refusal_code", "processor_observation_count",
                          "admitted_attempt_count", "terminal_outcome_count", "terminal_outcome"}


@pytest.fixture
def successor_pins(tmp_path, monkeypatch):
    def generated_pin(name):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = name.encode("ascii")
        path.write_bytes(raw)
        return listener.receipt_a.file_pin(path, raw)

    sources = [dict(generated_pin(name), path=name) for name in listener.REQUIRED_SOURCES]
    runtime, launcher, config, detector, recognizer = [
        generated_pin(name) for name in ("runtime.dll", "python.exe", "OCR.yaml", "det.model", "rec.model")
    ]
    profile = dict(runtime=[runtime], launcher=launcher, configuration=config, detector=[detector],
                   recognizer=[recognizer], controls_manifest=None)
    extra = generated_pin("base.py")
    # The base owns source coverage; the successor owns the effective source identity.
    draft = dict(scope=listener.backend.PROTOTYPE_SCOPE, profile=profile,
                 source_pins=[dict(extra, sha256="0" * 64)], receipt_method={"verification": None},
                 gate_policy_sha256=listener.backend.gate.GROCERY_LIVE_GATE_V1.policy_sha256)
    settings = tmp_path / "base.json"
    base_sha = sha256(listener.receipt_a.write_json(settings, draft)).hexdigest()
    manifest = dict(schema="pantryproof-m4-listener-pins-v1", base_manifest_sha256=base_sha,
                    packages=dict(listener.receipt_a.PACKAGES), source_pins=sources + [dict(extra, path="base.py")],
                    runtime_model_pins=[runtime, launcher, config, detector, recognizer])
    path = tmp_path / listener.PINS.name
    monkeypatch.setattr(listener.receipt_a, "ROOT", tmp_path)
    monkeypatch.setattr(listener, "PINS", path)
    monkeypatch.setattr(listener.serve_local_ocr, "_SETTINGS", settings)
    monkeypatch.setattr(listener.serve_local_ocr, "_SETTINGS_SHA", base_sha)
    monkeypatch.setattr(listener, "verify_runtime", lambda _: None)

    def write():
        raw = json.dumps(manifest).encode("ascii")
        path.write_bytes(raw)
        return sha256(raw).hexdigest()

    return SimpleNamespace(path=path, manifest=manifest, profile=profile, write=write)


def test_m4_listener_selects_v4_manifest():
    assert listener.PINS == listener.receipt_a.ROOT / "data/working/m4_listener/source-runtime-pins-v4.json"


def test_m4_b02_accepts_exact_successor_pins(successor_pins):
    digest = successor_pins.write()
    profile, pin = listener.verify_pins(digest)
    assert profile == successor_pins.profile
    assert pin == listener.receipt_a.file_pin(successor_pins.path, successor_pins.path.read_bytes())


def test_m4_b02_rejects_wrong_manifest_digest(successor_pins):
    successor_pins.write()
    with pytest.raises(listener.ListenerRefusal, match="DIGEST_OR_SIZE"):
        listener.verify_pins("0" * 64)


def test_m4_b02_rejects_legacy_or_missing_manifest(successor_pins):
    path = successor_pins.path
    legacy = path.with_name("source-runtime-pins-v2.json")
    legacy.write_bytes(b"generated former manifest")
    legacy_sha = sha256(legacy.read_bytes()).hexdigest()
    current_sha = successor_pins.write()
    with pytest.raises(listener.ListenerRefusal, match="DIGEST_OR_SIZE"):
        listener.verify_pins(legacy_sha)
    path.unlink()
    with pytest.raises(FileNotFoundError):
        listener.verify_pins(current_sha)
    assert legacy.is_file()


def test_m4_b02_rejects_source_identity_mismatch(successor_pins):
    digest = successor_pins.write()
    source = successor_pins.path.parent / listener.REQUIRED_SOURCES[0]
    source.write_bytes(b"X" * source.stat().st_size)
    with pytest.raises(listener.backend.t13.HostError, match="file identity"):
        listener.verify_pins(digest)


def test_m4_b02_rejects_inconsistent_pin_coverage(successor_pins):
    sources = successor_pins.manifest["source_pins"]
    required = sources.pop(0)
    with pytest.raises(listener.ListenerRefusal, match="SOURCE_OR_RUNTIME_PIN_SET"):
        listener.verify_pins(successor_pins.write())
    sources.extend([required, required])
    with pytest.raises(listener.ListenerRefusal, match="SOURCE_OR_RUNTIME_PIN_SET"):
        listener.verify_pins(successor_pins.write())


def test_m4_b02_rejects_runtime_model_configuration_mismatch(successor_pins):
    digest = successor_pins.write()
    for name in ("runtime.dll", "det.model", "OCR.yaml"):
        path = successor_pins.path.parent / name
        original = path.read_bytes()
        path.write_bytes(b"X" * len(original))
        with pytest.raises(listener.backend.t13.HostError, match="file identity"):
            listener.verify_pins(digest)
        path.write_bytes(original)
    successor_pins.manifest["packages"]["paddlex"] = "0"
    with pytest.raises(listener.ListenerRefusal, match="STATIC_CONFIGURATION"):
        listener.verify_pins(successor_pins.write())

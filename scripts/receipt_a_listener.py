"""Authorize and run one conventional Receipt A request on local IPv4 HTTP."""

import argparse
from hashlib import sha256
from http import HTTPStatus
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
from secrets import token_hex
from struct import unpack_from
from subprocess import CREATE_NO_WINDOW, PIPE, Popen, TimeoutExpired
import sys
from threading import Lock
from time import monotonic, time
from types import SimpleNamespace
from uuid import uuid4

from pipeline.contracts import SourceEvidenceDecision, SourceProcessingStatus
from pipeline.proposed.receipt_research_v1 import ResearchMethodState
from scripts import receipt_a_session as receipt_a, serve_local_ocr


backend = serve_local_ocr.backend
http = backend.http
PINS = receipt_a.ROOT / "data/working/m4_listener/source-runtime-pins-v4.json"
SCOPE = "M4_RECEIPT_A_ANDROID_DEVELOPMENT_ONLY"
WINDOW = 1800
OWNERS = {"Leng Wei Heng", "Tai Yong Xin"}
TRANSPORTS = {"emulator": "10.0.2.2", "usb": "127.0.0.1"}
TRANSFORM = "T09_LIVE_FULL_FRAME_PNG"
DIGEST = re.compile(r"[0-9a-f]{64}")
UUID4 = r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
REQUIRED_SOURCES = (
    "scripts/receipt_a_listener.py", "scripts/serve_local_ocr.py",
    "scripts/receipt_a_session.py", "scripts/prototype_integration.ps1",
    "pipeline/subprocess_ocr_provider.py",
)


class ListenerRefusal(ValueError):
    """Fixed, receipt-free operator refusal."""


def read_pinned(path, digest, limit):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit or sha256(raw).hexdigest() != digest:
        raise ListenerRefusal("FILE_DIGEST_OR_SIZE_MISMATCH")
    return raw


def decode(raw):
    return json.loads(raw, object_pairs_hook=backend.t13._unique_pairs)


def verify_runtime(profile):
    if (sys.version_info[:3] != (3, 13, 7) or ":bcee1c3," not in sys.version
            or sys.platform != "win32" or not sys._is_gil_enabled()
            or not backend._same_path(sys.executable, profile["launcher"]["path"])
            or not backend._same_path(sys._base_executable, profile["launch"]["executable"])
            or {name: version(name) for name in receipt_a.PACKAGES} != receipt_a.PACKAGES):
        raise ListenerRefusal("PYTHON_OR_OCR_RUNTIME_IDENTITY_MISMATCH")


def verify_pins(digest):
    raw = read_pinned(PINS, digest, 131072)
    pins = decode(raw)
    draft = backend._read_manifest(str(serve_local_ocr._SETTINGS), serve_local_ocr._SETTINGS_SHA,
                                   scope=backend.PROTOTYPE_SCOPE)
    profile = draft["profile"]
    if (pins["schema"] != "pantryproof-m4-listener-pins-v1"
            or pins["base_manifest_sha256"] != serve_local_ocr._SETTINGS_SHA
            or pins["packages"] != receipt_a.PACKAGES
            or profile["controls_manifest"] is not None
            or draft["receipt_method"]["verification"] is not None
            or draft["gate_policy_sha256"] != backend.gate.GROCERY_LIVE_GATE_V1.policy_sha256):
        raise ListenerRefusal("STATIC_CONFIGURATION_MISMATCH")
    verify_runtime(profile)
    source = [dict(pin, path=str(receipt_a.ROOT / pin["path"])) for pin in pins["source_pins"]]
    source_by_path = {pin["path"]: pin for pin in source}
    runtime = [source_by_path.get(pin["path"], pin) for pin in (
        *profile["runtime"], profile["launcher"], profile["configuration"],
        *profile["detector"], *profile["recognizer"],
    )]
    expected = {pin["path"] for pin in draft["source_pins"]}
    expected.update(str(receipt_a.ROOT / path) for path in REQUIRED_SOURCES)
    checked = source_by_path.keys()
    if pins["runtime_model_pins"] != runtime or len(checked) != len(source) or not expected <= checked:
        raise ListenerRefusal("SOURCE_OR_RUNTIME_PIN_SET_MISMATCH")
    deadline = backend._preflight_deadline()
    for item in (*source, *runtime):
        backend._verify_file(backend._parse_pin(item), deadline)
    return profile, receipt_a.file_pin(PINS, raw)


def prepared_scope(pins_sha):
    return {
        "schema": "pantryproof-m4-listener-prepared-v1", "scope": SCOPE,
        "receipt_id": receipt_a.RECEIPT_ID, "original_sha256": receipt_a.RECEIPT_SHA256,
        "pins_sha256": pins_sha, "formal_research": False, "bind": "127.0.0.1:8765",
        "route": http.ROUTE, "request_content_type": http.CONTENT_TYPE,
        "response_schema": http.REVIEW_SCHEMA, "window_seconds": WINDOW,
        "maximum_admissions": 1,
        "controls": {
            "physical_disconnection_required": True,
            "network_observation": receipt_a.NETWORK_OBSERVATION,
            "credential": "BEARER_64_HEX_SESSION_ONLY",
            "private_session_root": str(receipt_a.PRIVATE),
            "public_transmission": False,
            "shutdown": "REVOKE_CLOSE_DRAIN_AND_VERIFY_SCRATCH_ABSENCE",
        },
    }


def verify_prepared(prepared, pins_sha):
    required = prepared_scope(pins_sha)
    if (type(prepared) is not dict or prepared.keys() != required.keys() | {
            "session_id", "transport", "transform", "prepared_at_unix_s", "authorization_expires_unix_s",
        } or any(type(prepared[k]) is not type(v) or prepared[k] != v for k, v in required.items())
            or not isinstance(prepared["session_id"], str) or not re.fullmatch(r"[0-9a-f]{32}", prepared["session_id"])
            or prepared["transport"] not in TRANSPORTS):
        raise ListenerRefusal("PREPARED_SCOPE_MISMATCH")
    issued, expires = prepared["prepared_at_unix_s"], prepared["authorization_expires_unix_s"]
    if (type(issued) is not int or type(expires) is not int or not 0 < issued <= time() < expires):
        raise ListenerRefusal("AUTHORIZATION_EXPIRED_OR_NOT_YET_VALID")
    transform = prepared["transform"]
    if (type(transform) is not dict or transform.keys() != {"mode", "source_sha256", "png_sha256", "width", "height",
                              "apk_sha256", "device_fingerprint"}
            or transform["mode"] != TRANSFORM or transform["source_sha256"] != receipt_a.RECEIPT_SHA256
            or any(not isinstance(transform[k], str) or not DIGEST.fullmatch(transform[k])
                   for k in ("png_sha256", "apk_sha256"))
            or any(type(transform[k]) is not int or not 1 <= transform[k] <= http.MAX_IMAGE_DIMENSION
                   for k in ("width", "height"))
            or not isinstance(transform["device_fingerprint"], str)
            or not 1 <= len(transform["device_fingerprint"]) <= 512):
        raise ListenerRefusal("ANDROID_TRANSFORMATION_PROVENANCE_REQUIRED")
    return transform


def verify_decisions(decisions, authorization_sha, confirmed):
    if (type(decisions) is not list or len(decisions) != 2
            or {row["owner"] for row in decisions} != OWNERS
            or any(row.keys() != {"owner", "decision", "authorization_sha256", "decided_at_utc", "evidence_reference"}
                   or row["decision"] != "APPROVED" or row["authorization_sha256"] != authorization_sha
                   or not 0 < receipt_a.utc_epoch(row["decided_at_utc"]) <= confirmed
                   or not isinstance(row["evidence_reference"], str) or not row["evidence_reference"].strip()
                   for row in decisions)):
        raise ListenerRefusal("BOTH_FRESH_OWNER_DECISIONS_REQUIRED")


def prepare(pins_sha, transport, binding_path, expires):
    with _private_file(binding_path).open("rb") as stream:
        binding = stream.read(16385)
    if len(binding) > 16384:
        raise ListenerRefusal("ANDROID_TRANSFORMATION_PROVENANCE_REQUIRED")
    session_id = uuid4().hex
    prepared = dict(prepared_scope(pins_sha), session_id=session_id, transport=transport, transform=decode(binding),
                    prepared_at_unix_s=int(time()), authorization_expires_unix_s=expires)
    verify_prepared(prepared, pins_sha)
    prefix = receipt_a.PRIVATE / f"m4-receipt-a-{session_id}"
    prepared_path = prefix.with_suffix(".prepared.json")
    prepared_pin = receipt_a.file_pin(prepared_path, receipt_a.write_json(prepared_path, prepared))
    authorization_path = prefix.with_suffix(".authorization.json")
    authorization = dict(schema="pantryproof-m4-listener-authorization-v2", session_id=session_id, prepared=prepared_pin)
    return prepared_pin, receipt_a.file_pin(authorization_path, receipt_a.write_json(authorization_path, authorization))


def read_prepared(authorization, pins_sha, decisions):
    if (type(authorization) is not dict or authorization.keys() != {"schema", "session_id", "prepared"}
            or authorization["schema"] != "pantryproof-m4-listener-authorization-v2"):
        raise ListenerRefusal("AUTHORIZATION_SCOPE_MISMATCH")
    pin = backend._parse_pin(authorization["prepared"])
    path = _private_file(Path(pin.path))
    raw = read_pinned(path, pin.sha256, 16384)
    prepared = decode(raw)
    verify_prepared(prepared, pins_sha)
    if len(raw) != pin.length or prepared["session_id"] != authorization["session_id"]:
        raise ListenerRefusal("PREPARED_SESSION_IDENTITY_MISMATCH")
    if any(receipt_a.utc_epoch(row["decided_at_utc"]) < prepared["prepared_at_unix_s"] for row in decisions):
        raise ListenerRefusal("OWNER_DECISIONS_PREDATE_PREPARATION")
    return prepared, authorization["prepared"]


def _private_file(path):
    private = receipt_a.PRIVATE
    if (not private.is_dir() or private.resolve() != private or path.parent != private
            or path.resolve() != path or path.is_symlink()):
        raise ListenerRefusal("PRIVATE_SESSION_PATH_REQUIRED")
    return path


def activate(confirmed, expires, profile, pins, authorization_pin, decisions_pin, prepared, prepared_pin):
    now = time()
    if not (0 < confirmed <= now and 0 < expires - confirmed <= WINDOW
            and expires - now > http.Deadlines().overall and expires <= prepared["authorization_expires_unix_s"]):
        raise ListenerRefusal("PHYSICAL_ATTESTATION_EXPIRED_OR_TOO_SHORT")
    offline = receipt_a.OfflineObservation()
    if offline.unavailable(force=True):
        raise ListenerRefusal("WINDOWS_HOST_OFFLINE_CONTROL_REFUSED")
    # Validate the authoritative input without decoding it or retaining a copy.
    original = receipt_a.ORIGINAL
    if original.resolve() != original or original.is_symlink():
        raise ListenerRefusal("ORIGINAL_RECEIPT_PATH_MISMATCH")
    read_pinned(original, receipt_a.RECEIPT_SHA256, 32 * 1024 * 1024)
    directory = receipt_a.PRIVATE / f"m4-receipt-a-{prepared['session_id']}"
    directory.mkdir()  # Consume this prepared session even if startup subsequently fails.
    controls_path = directory / "controls.json"
    controls = dict(scope=backend.PROTOTYPE_SCOPE, network_observation=receipt_a.NETWORK_OBSERVATION,
                    physical_disconnection_confirmed_unix_s=confirmed, expires_unix_s=expires)
    control_pin = receipt_a.file_pin(controls_path, receipt_a.write_json(controls_path, controls))
    manifest_path = directory / "session.json"
    manifest = dict(session_id=prepared["session_id"], prepared=prepared_pin, authorization=authorization_pin,
                    decisions=decisions_pin, controls=control_pin,
                    source_runtime_pins=pins, scope=SCOPE, receipt_id=receipt_a.RECEIPT_ID,
                    original_sha256=receipt_a.RECEIPT_SHA256, formal_research=False,
                    transform=prepared["transform"], transport=prepared["transport"],
                    bind=prepared["bind"], expires_unix_s=expires)
    identity = sha256(receipt_a.write_json(manifest_path, manifest)).hexdigest()
    session = receipt_a.PrototypeSessionV1(SimpleNamespace(
        controls_manifest=backend._parse_pin(control_pin), minimum_work_ns=profile["minimum_work_ns"],
        teardown_reserve_ns=profile["teardown_reserve_ns"],
    ))

    def evidence_changed():
        try:
            read_pinned(manifest_path, identity, 16384)
            for pin in (prepared_pin, authorization_pin, decisions_pin, pins):
                read_pinned(Path(pin["path"]), pin["sha256"], 131072)
        except (OSError, ListenerRefusal):
            return True
        return False

    return directory, identity, session, offline, evidence_changed


class ReceiptAdmission:
    """Bind the one Android-generated ID pair to the preapproved exact upload."""

    def __init__(self, transform):
        self.digest = transform["png_sha256"]
        self.dimensions = transform["width"], transform["height"]
        self.binding = None

    def __call__(self, request):
        if request.response_schema != http.REVIEW_SCHEMA:
            return HTTPStatus.NOT_ACCEPTABLE
        if (not re.fullmatch("selected-request-" + UUID4, request.request_id)
                or not re.fullmatch("selected-image-" + UUID4, request.image_id)):
            return HTTPStatus.FORBIDDEN
        image = request.encoded_image
        if sha256(image).hexdigest() != self.digest or unpack_from(">II", image, 16) != self.dimensions:
            return HTTPStatus.FORBIDDEN
        if self.binding is not None:
            return HTTPStatus.CONFLICT
        self.binding = request.request_id, request.image_id
        return None


def provision_credential(session, powershell):
    token = token_hex(32).encode("ascii")
    args = [str(powershell), "-NoProfile", "-Sta", "-File",
            str(receipt_a.ROOT / "scripts/prototype_integration.ps1"), "-Action", "ShowReceiptAListenerCredential"]
    with Popen(args, stdin=PIPE, creationflags=CREATE_NO_WINDOW) as prompt:
        try:
            prompt.stdin.write(token + b"\n")
            prompt.stdin.close()
            while session.permits(monotonic() + http.Deadlines().overall):
                try:
                    if prompt.wait(timeout=0.25) != 0:
                        raise ListenerRefusal("CREDENTIAL_ENTRY_CANCELLED")
                    return token
                except TimeoutExpired:
                    continue
            raise ListenerRefusal("SESSION_INACTIVE_DURING_CREDENTIAL_ENTRY")
        finally:
            if prompt.poll() is None:
                prompt.kill()
                prompt.wait()


def run_listener(directory, identity, session, offline, evidence_changed, prepared, get_credential):
    scratch = directory / "scratch"
    report = {"session_sha256": identity, "status": "LISTENER_REFUSED",
              "listener_started": False, "listener_closed": True, "request_drained": False}
    admission = ReceiptAdmission(prepared["transform"])
    provider = None
    observations = Lock()
    attempt_details = {}
    terminal = None

    def on_bound(address):
        report.update(listener_started=True, listener_closed=False)
        print("M4_RECEIPT_A_LISTENING", *address, identity, flush=True)

    def observe_attempt(attempt):
        if type(attempt) is not backend.t10.RetainedLocalImageAttemptV0:
            return
        with observations:
            if attempt_details or admission.binding != (attempt.request_id, attempt.image_id):
                return
            source = attempt.source_evidence or attempt.adapted_source
            failure = attempt.failure
            refusal = http.ProcessingCause.__members__.get(attempt.refusal_code)
            details = {
                "ocr_evidence_available": attempt.source_evidence is not None,
                "processing_refused": failure is not None or attempt.refusal_code is not None,
                "provider_refusal_code": refusal.value if refusal else None,
            }
            if type(failure) is backend.t10.LocalImageFailureV0:
                details["processing_failure_stage"], details["processing_failure_code"], _ = failure.value
            if source is not None and type(source.processing_status) is SourceProcessingStatus:
                details["source_processing_status"] = source.processing_status.value
                if source.processing_status is SourceProcessingStatus.OCR_COMPLETED:
                    details["ocr_completed_empty"] = not source.tokens
            if attempt.gate is not None and type(attempt.gate.result.decision) is SourceEvidenceDecision:
                details["source_gate_decision"] = attempt.gate.result.decision.value
            if attempt.proposed is not None and type(attempt.proposed.state) is ResearchMethodState:
                details["proposed_readiness"] = attempt.proposed.state.value
            attempt_details.update(details)

    def observe_terminal(outcome):
        nonlocal terminal
        if type(outcome) is not http.AdmittedReceiptOutcome:
            return
        with observations:
            if terminal is not None or admission.binding != (outcome.request_id, outcome.image_id):
                return
            if outcome.status in ("RESULT_AVAILABLE", "SOURCE_EVIDENCE_INSUFFICIENT"):
                if outcome.cause is not None:
                    return
            elif outcome.status not in ("PROCESSING_FAILED", "PROCESSING_UNAVAILABLE") or type(outcome.cause) is not http.ProcessingCause:
                return
            terminal = {"status": outcome.status, "failure_stage": outcome.failure_stage.value if outcome.cause else None,
                        "failure_code": outcome.cause.value if outcome.cause else None}

    try:
        scratch.mkdir()
        provider, method = serve_local_ocr.configured_backend(scratch_dir=scratch)
        session.observe_runtime(offline.unavailable, evidence_changed, lambda: provider._quarantined)
        if not session.permits(monotonic() + http.Deadlines().overall):
            raise ListenerRefusal("SESSION_NO_LONGER_PERMITS_LISTENING")
        token = get_credential(session)
        if not session.permits(monotonic() + http.Deadlines().overall):
            raise ListenerRefusal("SESSION_NO_LONGER_PERMITS_LISTENING")
        with serve_local_ocr.receipt_service(
            provider, method, token, session=session, request_admission=admission,
            attempt_observer=observe_attempt, allowed_host=TRANSPORTS[prepared["transport"]],
        ) as service:
            # The existing composition yields the A06 service before any connection is served.
            service._terminal_observer = observe_terminal
            report["stop_reason"] = http.serve_bounded(
                service, active=session.controls_valid, revoke=session.revoke, on_bound=on_bound,
            )
            report["listener_closed"] = True
        report["request_drained"] = True
        report["offline_at_shutdown"] = not offline.unavailable(force=True)
        if (report["stop_reason"] == "SESSION_INACTIVE" and monotonic() * 1_000_000_000 >= session.deadline_ns
                and report["offline_at_shutdown"] and session.evidence_unchanged() and not evidence_changed()):
            report["stop_reason"] = "SESSION_EXPIRED"
        if (report["stop_reason"] in {"OPERATOR_STOP", "SESSION_EXPIRED"} and report["offline_at_shutdown"]
                and session.evidence_unchanged() and not evidence_changed()):
            report["status"] = "LISTENER_STOPPED"
        else:
            report["status"] = "SESSION_CONTROL_REFUSED"
    finally:
        session.revoke()
        report["session_revoked"] = not session.is_active()
        with observations:
            report.update(attempt_details)
            report["admitted_attempt_count"] = int(admission.binding is not None)
            report["processor_observation_count"] = int(bool(attempt_details))
            report["terminal_outcome_count"] = int(terminal is not None)
            report["terminal_outcome"] = terminal
            if admission.binding is not None:
                report["request_id"], report["image_id"] = admission.binding
        try:
            if os.path.lexists(scratch):
                scratch.rmdir()  # Leave unexpected residue in private custody.
        except OSError:
            pass
        report["scratch_absent"] = not os.path.lexists(scratch)
        report["provider_quarantined"] = provider is not None and provider._quarantined
        if (not report["scratch_absent"] or not report["listener_closed"] or report["provider_quarantined"]
                or (report["listener_started"] and not report["request_drained"])):
            report["status"] = "TEARDOWN_UNCONFIRMED"
        receipt_a.write_json(directory / "outcome.json", report)
        print("M4_RECEIPT_A_OUTCOME", report["status"], flush=True)
    return 0 if report["status"] == "LISTENER_STOPPED" else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    check = sub.add_parser("check")
    check.add_argument("pins_sha")
    preparation = sub.add_parser("prepare")
    preparation.add_argument("pins_sha")
    preparation.add_argument("transport", choices=tuple(TRANSPORTS))
    preparation.add_argument("binding", type=Path)
    preparation.add_argument("authorization_expires", type=receipt_a.utc_epoch)
    run = sub.add_parser("run")
    run.add_argument("confirmed", type=receipt_a.utc_epoch)
    run.add_argument("expires", type=receipt_a.utc_epoch)
    run.add_argument("pins_sha")
    run.add_argument("authorization", type=Path)
    run.add_argument("authorization_sha")
    run.add_argument("decisions", type=Path)
    run.add_argument("decisions_sha")
    run.add_argument("powershell", type=Path)
    run.add_argument("--physical-disconnection-confirmed", action="store_true")
    args = parser.parse_args(argv)
    stage = "STATIC_PINS"
    try:
        if args.action == "run":
            os.environ.pop(http.TOKEN_ENV, None)
            if not args.physical_disconnection_confirmed:
                raise ListenerRefusal("PHYSICAL_ATTESTATION_REQUIRED")
        profile, pins = verify_pins(args.pins_sha)
        if args.action == "check":
            serve_local_ocr.configured_backend()
            print("M4_RECEIPT_A_STATIC_CHECK_OK", pins["sha256"])
            return 0
        if args.action == "prepare":
            stage = "PREPARATION"
            prepared, authorization = prepare(args.pins_sha, args.transport, args.binding, args.authorization_expires)
            print("M4_RECEIPT_A_PREPARED", prepared["path"], prepared["sha256"])
            print("M4_RECEIPT_A_AUTHORIZATION_FOR_REVIEW", authorization["path"], authorization["sha256"])
            return 0
        stage = "OWNER_AUTHORIZATION"
        authorization_raw = read_pinned(_private_file(args.authorization), args.authorization_sha, 16384)
        authorization = decode(authorization_raw)
        decisions = read_pinned(_private_file(args.decisions), args.decisions_sha, 16384)
        decisions_record = decode(decisions)
        verify_decisions(decisions_record, args.authorization_sha, args.confirmed)
        stage = "PREPARED_ARTIFACTS"
        prepared, prepared_pin = read_prepared(authorization, args.pins_sha, decisions_record)
        stage = "SESSION_ACTIVATION"
        directory, identity, session, offline, evidence_changed = activate(
            args.confirmed, args.expires, profile, pins, receipt_a.file_pin(args.authorization, authorization_raw),
            receipt_a.file_pin(args.decisions, decisions), prepared, prepared_pin,
        )
        stage = "LISTENER"
        print("M4_RECEIPT_A_SESSION", identity, directory, flush=True)
        return run_listener(directory, identity, session, offline, evidence_changed, prepared,
                            lambda active: provision_credential(active, args.powershell))
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        reason = str(error) if isinstance(error, ListenerRefusal) else type(error).__name__
        print("M4_RECEIPT_A_REFUSED", stage, reason, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

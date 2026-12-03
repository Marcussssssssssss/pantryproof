"""One offline Receipt A exchange using the existing conventional backend."""
import argparse
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from hashlib import sha256
from http.client import HTTPResponse
from importlib.metadata import version
from io import BytesIO
import json
from pathlib import Path
from secrets import token_hex
from socket import socketpair
import sys
from threading import Lock, Thread
from time import monotonic, monotonic_ns, time
from types import SimpleNamespace

from PIL import Image, ImageOps

from evaluation.research_runner_v0 import source_digest
from pipeline.baseline_b1 import extract_b1
from pipeline.baseline_b3 import apply_b3
from pipeline.gate_c_live_source_gate_v0 import check_image_dimensions_v0
from pipeline.native_local_image_dev_controls_v0 import NETWORK_OBSERVATION, PrototypeSessionV1, _offline_sample
from pipeline.presentation_v1.review_conformance import decode_and_validate_receipt_review_v1
from scripts import serve_local_ocr


ROOT = Path(__file__).resolve().parents[1]
PRIVATE = Path(r"C:\Users\Marcus\AppData\Local\PantryProofPrototypeSession")
STATIC_PINS = ROOT / "config/receipt_a_conventional_pins.json"
APPROVAL = Path(r"C:\Users\Marcus\.codex\attachments\21b48b56-9b4d-4e0b-8b71-b6be93bc2541\Pasted text.txt")
APPROVAL_SHA256 = "aa164ea683fb638b6ce926b1bc529fba490a2ed86d6fea30d8b5150d964456d9"
RECEIPT_ID = "phys-53d4fd7f0128-c014"
RECEIPT_SHA256 = "c40dd5b6e4eac70ce723615e13a3cae2d42de4d8f4a22cd4b76422a2012dcd43"
ORIGINAL = ROOT / ("data/working/supplementary/incoming/originals/phys-53d4fd7f0128/"
                   f"contributor-unresolved/transaction-unresolved/{RECEIPT_ID}.jpg")
PACKAGES = {"paddleocr": "3.7.0", "paddlex": "3.7.2", "paddlepaddle": "3.3.1"}
backend = serve_local_ocr.backend
http = backend.http


def file_pin(path, data):
    return {"path": str(path), "length": len(data), "sha256": sha256(data).hexdigest()}


def verify_static(expected_sha=None):
    """Bind the reviewed change and additions to the unchanged prototype draft."""
    draft = backend._read_manifest(str(serve_local_ocr._SETTINGS), serve_local_ocr._SETTINGS_SHA,
                                   scope=backend.PROTOTYPE_SCOPE)
    profile = draft["profile"]
    raw = STATIC_PINS.read_bytes()
    if expected_sha is not None and sha256(raw).hexdigest() != expected_sha:
        raise ValueError("Conventional pin set differs from the checked identity")
    pins = json.loads(raw, object_pairs_hook=backend.t13._unique_pairs)
    if (pins["base_manifest_sha256"] != serve_local_ocr._SETTINGS_SHA
            or profile["controls_manifest"] is not None or draft["receipt_method"]["verification"] is not None
            or draft["gate_policy_sha256"] != backend.gate.GROCERY_LIVE_GATE_V1.policy_sha256
            or sys.version_info[:3] != (3, 13, 7) or ":bcee1c3," not in sys.version
            or sys.platform != "win32" or not sys._is_gil_enabled()
            or not backend._same_path(sys.executable, profile["launcher"]["path"])
            or not backend._same_path(sys._base_executable, profile["launch"]["executable"])
            or {name: version(name) for name in PACKAGES} != PACKAGES
            or sha256(APPROVAL.read_bytes()).hexdigest() != APPROVAL_SHA256):
        raise ValueError("Static authorization or runtime identity")
    additions = {str(ROOT / item["path"]): {**item, "path": str(ROOT / item["path"])}
                 for item in pins["reviewed_pins"]}
    required = ("scripts/receipt_a_session.py", "scripts/prototype_integration.ps1",
                "scripts/serve_local_ocr.py", "pipeline/subprocess_ocr_provider.py",
                "scripts/synthetic_receipt_backend_smoke_v0.py", "scripts/receipt_a_evaluation.py")
    if any(str(ROOT / name) not in additions for name in required):
        raise ValueError("Conventional source pins missing")
    checked = {item["path"]: item for item in (
        *draft["source_pins"], *profile["runtime"], profile["launcher"], profile["configuration"],
        *profile["detector"], *profile["recognizer"],
    )}
    checked.update(additions)
    deadline = backend._preflight_deadline()
    for item in checked.values():
        backend._verify_file(backend._parse_pin(item), deadline)
    return draft, file_pin(STATIC_PINS, raw)


class OfflineObservation:
    """Share one bounded Windows observation between HTTP and OCR polling."""

    def __init__(self):
        self._lock = Lock()
        self._next = 0
        self._lost = False

    def unavailable(self, *, force=False):
        with self._lock:
            if not self._lost and (force or monotonic() >= self._next):
                try:
                    self._lost = not _offline_sample(monotonic_ns() + 2_000_000_000)
                except Exception:
                    self._lost = True
                self._next = monotonic() + 0.5
            return self._lost


class SessionRefusal(ValueError):
    """An operator-facing refusal with no receipt content."""


def utc_epoch(value):
    return int(datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


def activate(confirmed, expires, static_pin, profile):
    now = time()
    if not (0 < confirmed <= now and 0 < expires - confirmed <= 14_400
            and expires - now > http.Deadlines().overall):
        raise SessionRefusal("Physical attestation times invalid or expired")
    offline = OfflineObservation()
    if offline.unavailable(force=True):
        raise SessionRefusal("Windows host offline control refused")
    if not PRIVATE.is_dir() or PRIVATE.resolve() != PRIVATE or PRIVATE.is_symlink():
        raise SessionRefusal("Private session directory refused")
    directory = PRIVATE / f"receipt-a-{confirmed}"
    directory.mkdir()  # Exclusive per physical attestation, including on failure.
    controls = dict(scope=backend.PROTOTYPE_SCOPE, network_observation=NETWORK_OBSERVATION,
                    physical_disconnection_confirmed_unix_s=confirmed, expires_unix_s=expires)
    path = directory / "controls.json"
    control_pin = file_pin(path, write_json(path, controls))
    session = PrototypeSessionV1(SimpleNamespace(
        controls_manifest=backend._parse_pin(control_pin), minimum_work_ns=profile["minimum_work_ns"],
        teardown_reserve_ns=profile["teardown_reserve_ns"],
    ))
    session.observe_runtime(offline.unavailable)
    if not session.permits(monotonic() + http.Deadlines().overall):
        raise SessionRefusal("Session expiry or controls refused")
    manifest = dict(scope="RECEIPT_A_CONVENTIONAL_DEVELOPMENT_ONLY", receipt_id=RECEIPT_ID,
                    original_sha256=RECEIPT_SHA256, approval_brief_sha256=APPROVAL_SHA256,
                    owner_approvals=["Leng Wei Heng", "Tai Yong Xin"], formal_research=False,
                    controls=control_pin, runtime_pins=static_pin, packages=PACKAGES, python=sys.version,
                    provider="SubprocessOcrProvider", expected_models=["PP-OCRv6_medium_det", "PP-OCRv6_medium_rec"],
                    preprocess="EXIF orientation, full-frame RGB resize if required, PNG, packed BGR8",
                    cpu_threads=2, orientation_models=False, unwarping=False,
                    gate_policy_sha256=backend.gate.GROCERY_LIVE_GATE_V1.policy_sha256)
    identity = sha256(write_json(directory / "session.json", manifest)).hexdigest()
    return directory, identity, session, offline


def _json_value(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (Decimal, date)):
        return str(value)
    raise TypeError(type(value).__name__)


def write_json(path, record):
    data = (json.dumps(record, default=_json_value, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
    with path.open("xb") as stream:
        stream.write(data)
    return data


def prepare_receipt(session):
    if type(session) is not PrototypeSessionV1 or not session.permits(monotonic() + http.Deadlines().overall):
        raise ValueError("Receipt admission lacks an active offline session")
    if ORIGINAL.resolve() != ORIGINAL or ORIGINAL.is_symlink():
        raise ValueError("Receipt A path differs")
    with ORIGINAL.open("rb") as stream:
        raw = stream.read(32 * 1024 * 1024 + 1)
    if len(raw) > 32 * 1024 * 1024 or sha256(raw).hexdigest() != RECEIPT_SHA256:
        raise ValueError("Receipt A original digest differs")
    with Image.open(BytesIO(raw), formats=("JPEG",)) as source:
        check_image_dimensions_v0(*source.size)
        original_size = source.size
        rgb = ImageOps.exif_transpose(source).convert("RGB")
    rgb.info.clear()
    for edge in (http.MAX_IMAGE_DIMENSION, 1200):
        rgb.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        with BytesIO() as stream:
            rgb.save(stream, format="PNG")
            png = stream.getvalue()
        if len(png) <= http.MAX_IMAGE_BYTES:
            return png, rgb.size, original_size
    raise ValueError("Receipt A exceeds HTTP image bounds")


def scoped_provider(provider, png_sha, request_id, image_id, observed):
    def recognize(request, context):
        if ((request.presentation.request_id, request.presentation.image_id) != (request_id, image_id)
                or request.image_sha256 != png_sha or sha256(request.encoded_image).hexdigest() != png_sha
                or observed):
            raise backend.t10.LocalImageProcessingRefusal("OCR_SOURCE_BINDING_MISMATCH")
        observed["attempted"] = True
        result = provider(request, context)
        if result.request is not request or result.image_sha256 != png_sha:
            raise backend.t10.LocalImageProcessingRefusal("OCR_SOURCE_BINDING_MISMATCH")
        observed["recognition"] = result
        return result

    return recognize


def exchange(service, png, token, request_id, image_id):
    """Exercise the real route against a connected local pair with no open listener."""
    port = http.DEFAULT_PORT
    head = (f"POST {http.ROUTE} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            f"Authorization: Bearer {token.decode('ascii')}\r\nContent-Type: {http.CONTENT_TYPE}\r\n"
            f"Content-Length: {len(png)}\r\nX-Request-Id: {request_id}\r\nX-Image-Id: {image_id}\r\n"
            f"X-Response-Schema: {http.REVIEW_SCHEMA}\r\nConnection: close\r\n\r\n").encode("ascii")
    client, server = socketpair()

    def handle():
        with server:
            service.handle_connection(server, port=port)

    worker = Thread(target=handle, daemon=True)
    try:
        with client:
            worker.start()
            client.settimeout(http.Deadlines().overall + 2)
            client.sendall(head + png)
            with HTTPResponse(client) as response:
                response.begin()
                body = response.read(http.MAX_REVIEW_BYTES + 1)
                if len(body) > http.MAX_REVIEW_BYTES:
                    raise ValueError("Receipt response exceeded its size limit")
                if response.status == 200 and response.getheader("Content-Type") != "application/json":
                    raise ValueError("Receipt response content type differs")
                return response.status, body
    finally:
        if worker.ident is not None:
            worker.join(http.Deadlines().overall)
            if worker.is_alive():
                raise RuntimeError("HTTP exchange teardown unconfirmed")
        else:
            server.close()


def retained_methods(attempt):
    results = dict.fromkeys(("B1", "B2", "B3", "PROPOSED"))
    unavailable = dict.fromkeys(results, "NO_COMMON_OCR")
    if attempt is not None and attempt.source_evidence is not None:
        unavailable = dict.fromkeys(results, "NO_OUTPUT")
        try:
            results["B1"] = extract_b1(attempt.source_evidence)
        except Exception:
            unavailable["B1"] = "EXTRACTION_FAILED"
        if attempt.b2_result is not None:
            results["B2"] = attempt.b2_result
            try:
                results["B3"] = (attempt.proposed.correction.b3 if attempt.proposed is not None
                                 else apply_b3(attempt.b2_result))
            except Exception:
                unavailable["B3"] = "EXTRACTION_FAILED"
            if attempt.b2_result.receipt_output is None:
                unavailable["PROPOSED"] = "SOURCE_GATE_FALLBACK"
        results["PROPOSED"] = attempt.proposed
        if attempt.proposed_failure is not None:
            unavailable["PROPOSED"] = attempt.proposed_failure
    return results, {name: state for name, state in unavailable.items() if results[name] is None}


def execute(directory, identity, session, offline):
    from scripts.receipt_a_evaluation import evaluate_development

    report = {"session_sha256": identity, "receipt_id": RECEIPT_ID, "status": "EXECUTION_REFUSED"}
    scratch = directory / "scratch"
    try:
        scratch.mkdir()
        png, dimensions, original_dimensions = prepare_receipt(session)
        png_sha = sha256(png).hexdigest()
        request_id, image_id = f"req-{identity[:32]}", f"img-{png_sha[:32]}"
        report.update(original_sha256=RECEIPT_SHA256, png_sha256=png_sha, dimensions=dimensions,
                      original_dimensions=original_dimensions, request_id=request_id, image_id=image_id)
        provider, method = serve_local_ocr.configured_backend(diagnostics_dir=directory, scratch_dir=scratch)
        session.observe_runtime(offline.unavailable, lambda: provider._quarantined)
        token = token_hex(32).encode("ascii")
        attempts, observed = [], {}
        recognize = scoped_provider(provider, png_sha, request_id, image_id, observed)
        started = monotonic()
        with serve_local_ocr.receipt_service(recognize, method, token, session=session,
                                            attempt_observer=attempts.append) as service:
            status, body = exchange(service, png, token, request_id, image_id)
        report.update(http_status=status, total_exchange_seconds=monotonic() - started)
        if offline.unavailable(force=True) or not session.controls_valid():
            raise ValueError("Host controls or teardown refused after execution")
        if status == 200:
            decode_and_validate_receipt_review_v1(
                body, expected_request_id=request_id, expected_image_id=image_id, consumer_mode="LIVE",
                expected_image_width=dimensions[0], expected_image_height=dimensions[1],
            )
            with (directory / "receipt-review-v1.json").open("xb") as stream:
                stream.write(body)
            report["review_sha256"] = sha256(body).hexdigest()
        attempt = attempts[0] if attempts else None
        if len(attempts) > 1:
            raise ValueError("One retained receipt attempt expected")
        recognition = observed.get("recognition")
        source = None if attempt is None else attempt.source_evidence
        ocr_digest = None if source is None else source_digest(source)
        write_json(directory / "ocr.json", dict(
            original_sha256=RECEIPT_SHA256, png_sha256=png_sha, source_sha256=ocr_digest,
            outcome="COMPLETED" if recognition is not None else "NO_RECOGNITION",
            source_binding=recognition is not None, recognition=None if recognition is None else recognition.payload,
            adapted=None if attempt is None else attempt.adapted_source, source=source))
        results, unavailable = retained_methods(attempt)
        write_json(directory / "methods.json", dict(
            source_sha256=ocr_digest, failure=None if attempt is None else attempt.failure,
            refusal=None if attempt is None else attempt.refusal_code,
            proposed_failure=None if attempt is None else attempt.proposed_failure,
            unavailable=unavailable, methods=results))
        write_json(directory / "evaluation.json", evaluate_development(
            PRIVATE / "receipt-a-reference.json", RECEIPT_ID, RECEIPT_SHA256, ocr_digest, results, session))
        report["status"] = "OCR_COMPLETED" if recognition is not None and status == 200 else "NO_COMPLETE_EXCHANGE"
        return 0 if report["status"] == "OCR_COMPLETED" else 2
    finally:
        session.revoke()
        try:
            if scratch.exists():
                scratch.rmdir()  # Preserve unexpected residue for investigation.
            report["scratch_absent"] = True
        except OSError:
            report["scratch_absent"] = False
            report["status"] = "TEARDOWN_UNCONFIRMED"
            raise
        finally:
            write_json(directory / "outcome.json", report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("check")
    run = sub.add_parser("run")
    run.add_argument("confirmed", type=utc_epoch)
    run.add_argument("expires", type=utc_epoch)
    run.add_argument("pins_sha")
    options = parser.parse_args()
    stage = "STATIC_PINS"
    try:
        draft, static_pin = verify_static(getattr(options, "pins_sha", None))
        if options.action == "check":
            serve_local_ocr.configured_backend()
            print("RECEIPT_A_STATIC_CHECK_OK", static_pin["sha256"])
            return 0
        stage = "OFFLINE_SESSION_ACTIVATION"
        directory, identity, session, offline = activate(options.confirmed, options.expires, static_pin, draft["profile"])
        print("RECEIPT_A_SESSION", identity, directory, flush=True)
        stage = "RECEIPT_EXECUTION"
        return execute(directory, identity, session, offline)
    except KeyboardInterrupt:
        return 130
    except SessionRefusal as error:
        print("RECEIPT_A_REFUSED", stage, str(error), file=sys.stderr)
        return 2
    except Exception as error:
        print("RECEIPT_A_REFUSED", stage, type(error).__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

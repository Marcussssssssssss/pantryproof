"""Authenticated IPv4-loopback receipt backend with the conventional OCR provider."""
from contextlib import contextmanager
from importlib.metadata import version
import os
from pathlib import Path
import sys
from tempfile import TemporaryFile

from pipeline.subprocess_ocr_provider import SubprocessOcrProvider, prepare_worker_font_cache
from scripts import dev_local_image_backend_v0 as backend


_SETTINGS = Path(__file__).resolve().parents[1] / "config/prototype_manifest.draft.json"
_SETTINGS_SHA = "08f59524a1e853ebce7c36eb016aa102de1c0d2be0fc9c3ad2e7c8de8592901f"
_DIAGNOSTICS_DIR = _SETTINGS.parents[1] / "data/working/task08"
_APPLICATION = _SETTINGS.with_name("application_development_v1.json")
_APPLICATION_SHA = "e0fb082ae1e793eefff4163c86b447174ae018b6a44241bff2b4f00d1df7f22d"


def _application_settings():
    """Resolve the local-development profile without opening an operational session."""
    settings = backend._read_manifest(str(_APPLICATION), _APPLICATION_SHA,
                                      scope="APPLICATION_DEVELOPMENT_LOOPBACK_V1")
    if (sys.platform != "win32" or sys.version_info[:3] != (3, 13, 7)
            or sys.prefix == sys.base_prefix
            or settings["gate_policy_sha256"] != backend.gate.GROCERY_LIVE_GATE_V1.policy_sha256
            or any(version(name) != expected for name, expected in (
                ("paddleocr", "3.7.0"), ("paddlex", "3.7.2"), ("paddlepaddle", "3.3.1")))):
        raise ValueError("Application OCR runtime or source gate differs from the development profile")
    profile = settings["profile"]
    for key in ("launcher", "configuration"):
        profile[key]["path"] = str(Path(sys.prefix) / profile[key]["path"])
    model_root = Path.home() / ".paddlex/official_models"
    for pin in (*profile["detector"], *profile["recognizer"]):
        pin["path"] = str(model_root / pin["path"])
    snapshot = settings["receipt_method"]["resource_snapshot"]
    snapshot["path"] = str(_APPLICATION.parents[1] / snapshot["path"])
    return settings


def configured_backend(*, l05_diagnostics=None, diagnostics_dir=None, scratch_dir=None, application_development=False):
    """Construct the same OCR and receipt method for the selected entry point."""
    settings = (_application_settings() if application_development else
                backend._read_manifest(str(_SETTINGS), _SETTINGS_SHA, scope=backend.PROTOTYPE_SCOPE))
    profile = settings["profile"]
    deadline = backend._preflight_deadline()
    config = backend._parse_pin(profile["configuration"])
    detector, recognizer = (tuple(map(backend._parse_pin, profile[key])) for key in ("detector", "recognizer"))
    launcher = backend._parse_pin(profile["launcher"])
    if not backend._same_path(sys.executable, launcher.path):
        raise ValueError("Use the existing PantryProof interpreter")
    for pin in (launcher, config, *detector, *recognizer):
        backend._verify_file(pin, deadline)
    method = backend._load_proposed_method(settings["receipt_method"])
    worker_font_cache = prepare_worker_font_cache() if application_development else None
    provider = SubprocessOcrProvider(config.path, Path(detector[0].path).parent, Path(recognizer[0].path).parent,
                                     l05_diagnostics=l05_diagnostics, diagnostics_dir=diagnostics_dir,
                                     scratch_dir=scratch_dir, worker_font_cache=worker_font_cache)
    return provider, method


@contextmanager
def receipt_service(provider, method, token, *, session=None, attempt_observer=None,
                    request_admission=None, allowed_host=None, reconstruction=None,
                    review_terminology=None):
    if not backend._TOKEN.fullmatch(token):
        raise ValueError("Existing bearer-token format required")
    if not backend._STARTUP.acquire(blocking=False):
        raise ValueError("Backend already active in this process")
    try:
        t10, gate, http = backend.t10, backend.gate, backend.http
        if t10._APPROVED_PROTOTYPE_RUNTIME is not None or gate._APPROVED_GROCERY_POLICY_SHA256 is not None:
            raise ValueError("Runtime approval slot is already occupied")
        runtime = t10.LocalImageRuntimeApprovalV0(provider, backend.LOCAL_IMAGE_SOURCE_SYSTEM)
        processor = t10.LocalImageReceiptProcessorV0(
            gate_policy=gate.GROCERY_LIVE_GATE_V1, runtime=runtime, proposed_method=method,
            attempt_observer=attempt_observer, reconstruction=reconstruction,
            review_terminology=review_terminology,
        )
        service = http.ReceiptHttpService(token, processor=t10.as_t09_receipt_processor_v0(processor),
                                          review_enabled=True, session=session,
                                          request_admission=request_admission, allowed_host=allowed_host)
        try:
            t10._APPROVED_PROTOTYPE_RUNTIME = runtime
            gate._APPROVED_GROCERY_POLICY_SHA256 = gate.GROCERY_LIVE_GATE_V1.policy_sha256
            yield service
        finally:
            service.stop()
            t10._APPROVED_PROTOTYPE_RUNTIME = None
            gate._APPROVED_GROCERY_POLICY_SHA256 = None
            if not service.drain(http.Deadlines().overall):
                raise RuntimeError("Backend teardown unconfirmed")
    finally:
        backend._STARTUP.release()


def serve(provider, method, token):
    with receipt_service(provider, method, token) as service:
        backend.http.serve_development(service)


def main():
    try:
        token = os.environ.pop(backend.http.TOKEN_ENV, "").encode("ascii")
        if not backend._TOKEN.fullmatch(token):
            raise ValueError("Missing bearer token")
        diagnostics_dir = _DIAGNOSTICS_DIR if os.environ.pop("PANTRYPROOF_OCR_DIAGNOSTICS", "") == "1" else None
        if diagnostics_dir is not None:
            with TemporaryFile(dir=diagnostics_dir):
                pass
        provider, method = configured_backend(diagnostics_dir=diagnostics_dir, application_development=True)
        serve(provider, method, token)
    except KeyboardInterrupt:
        return 130
    except Exception:
        print("LOCAL_OCR_BACKEND_REFUSED", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

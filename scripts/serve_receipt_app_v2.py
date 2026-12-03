"""Serve the local receipt app with the fitted full-arm PT1 verification profile."""

from hashlib import sha256
import os
from pathlib import Path
import sys
from threading import Event

from scripts.serve_local_ocr import backend, configured_backend, receipt_service


_ROOT = Path(__file__).resolve().parents[1]
_PROFILE = _ROOT / "config/application_proposed_full_pt1_v1.json"
_PROFILE_SHA256 = "2b0b81d85107b068c88ed05caae3f69a82fe546b378e44514805a439b8d7aaaf"
_SCOPE = "APPLICATION_DEVELOPMENT_PROPOSED_PT1_V1"


def configured_proposed_method():
    """Load the exact validation-selected method for the local application."""
    profile = backend._read_manifest(str(_PROFILE), _PROFILE_SHA256, scope=_SCOPE)
    packet = profile["receipt_method"]
    snapshot = packet["resource_snapshot"]
    if snapshot["path"] != "resources/receipt_pricecatcher_kl_v1.json":
        raise ValueError("Application resource path refused")
    method = backend._load_proposed_method({
        **packet, "resource_snapshot": {**snapshot, "path": str(_ROOT / snapshot["path"])},
    })
    if method.verification is None:
        raise ValueError("A fitted application verification profile is required")
    return method


def _report(message):
    try:
        print(message, flush=True)
    except (OSError, ValueError):
        pass


def _report_admission(request):
    """Record the prepared PNG identity for an authenticated, admitted request."""
    digest = sha256(request.encoded_image).hexdigest()
    _report(f"PANTRYPROOF_RECEIPT_ADMITTED request={request.request_id} image={request.image_id} png_sha256={digest}")


def _report_attempt(attempt):
    """Report processing stages without printing the receipt or its contents."""
    source = attempt.source_evidence or attempt.adapted_source
    ocr = source.processing_status.value if source is not None else "NO_OCR_EVIDENCE"
    tokens = len(source.tokens) if source is not None else 0
    gate = attempt.gate.result.decision.value if attempt.gate is not None else "NOT_REACHED"
    proposed = attempt.proposed.state.value if attempt.proposed is not None else "NOT_REACHED"
    failure = attempt.refusal_code or (attempt.failure.name if attempt.failure is not None else "NONE")
    _report(f"PANTRYPROOF_RECEIPT request={attempt.request_id} image={attempt.image_id} "
            f"ocr={ocr} tokens={tokens} gate={gate} proposed={proposed} failure={failure}")


def _announce_ready(address):
    print(f"PANTRYPROOF_COMPANION_READY http://{address[0]}:{address[1]} "
          "(authenticated; Proposed V2 full-pt1-conservative-v1)", flush=True)


def main():
    refused = "Configure a valid 64-character lowercase hexadecimal companion credential."
    try:
        token = os.environ.pop(backend.http.TOKEN_ENV, "").encode("ascii")
        if not backend._TOKEN.fullmatch(token):
            raise ValueError("Missing bearer token")
        refused = "The pinned Proposed V2 profile or PriceCatcher resource could not be loaded."
        method = configured_proposed_method()
        refused = "The pinned Python environment or local PP-OCRv6 models could not be loaded."
        provider, _ = configured_backend(application_development=True)
        refused = "Companion listener failed. Check that TCP port 8765 is free and retry."
        active = Event()
        active.set()
        with receipt_service(provider, method, token, attempt_observer=_report_attempt,
                             request_admission=_report_admission) as service:
            backend.http.serve_bounded(service, active=active.is_set, revoke=active.clear, on_bound=_announce_ready)
    except KeyboardInterrupt:
        return 130
    except Exception:
        print(f"LOCAL_PROPOSED_APP_BACKEND_REFUSED {refused}", file=sys.stderr)
        return 2
    print("PANTRYPROOF_COMPANION_STOPPED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

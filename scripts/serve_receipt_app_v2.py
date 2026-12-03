"""Run the authenticated PantryProof companion."""

import argparse
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
from ssl import PROTOCOL_TLS_SERVER, SSLContext, TLSVersion
import sys
from threading import Event

from scripts.serve_local_ocr import backend, configured_backend, receipt_service
from pipeline.native_local_image_provider_v0 import ProfiledLocalImageOcrRequest, RasterPreparationProfile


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


def profiled_receipt_ocr(provider):
    """Preserve the reconstruction study's Windows raster preparation."""
    def recognize(request, context):
        profiled = ProfiledLocalImageOcrRequest(
            request.presentation, request.content_type, request.encoded_image,
            request.image_sha256, request.gate_result_id, RasterPreparationProfile.MEDIAN_STRETCH_BGR8_V1,
        )
        return replace(provider(profiled, context), request=request)
    return recognize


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
          "(authenticated; Price-Verified Self-Correction Pipeline)", flush=True)


def wifi_identity(path: Path, token: bytes) -> tuple[SSLContext, str, bool]:
    """Keep one encrypted TLS identity and pin its exact leaf certificate."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    password = sha256(b"PantryProof companion TLS key\0" + token).hexdigest().encode("ascii")
    now = datetime.now(timezone.utc)
    created = not path.exists()
    if created:
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PantryProof Companion")])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
                .not_valid_after(now + timedelta(days=1825))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .sign(key, hashes.SHA256()))
        payload = cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(password),
        )
        identity_file = path.open("xb")
        try:
            with identity_file:
                identity_file.write(payload)
                identity_file.flush()
                os.fsync(identity_file.fileno())
        except OSError:
            path.unlink(missing_ok=True)
            raise
    else:
        cert = x509.load_pem_x509_certificate(path.read_bytes())
    if not cert.not_valid_before_utc <= now <= cert.not_valid_after_utc:
        raise ValueError("Wi-Fi certificate has expired or is not yet valid.")
    tls = SSLContext(PROTOCOL_TLS_SERVER)
    tls.minimum_version = TLSVersion.TLSv1_2
    tls.load_cert_chain(path, password=password)
    return tls, cert.fingerprint(hashes.SHA256()).hex(), created


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wifi-address")
    parser.add_argument("--wifi-identity", type=Path)
    parser.add_argument("--show-wifi-pairing", action="store_true")
    parser.add_argument("--runtime-assets", type=Path,
                        default=_ROOT / "local_workspace/row-repair-runtime")
    args = parser.parse_args(argv)
    if bool(args.wifi_address) != bool(args.wifi_identity):
        parser.error("Wi-Fi requires an address and a TLS identity path.")
    refused = "Configure a valid PantryProof pairing credential."
    try:
        token = os.environ.pop(backend.http.TOKEN_ENV, "").encode("ascii")
        if not backend._TOKEN.fullmatch(token):
            raise ValueError("Missing bearer token")
        wifi = None
        pin = None
        show_wifi_pairing = args.show_wifi_pairing
        if args.wifi_address:
            refused = "The Wi-Fi identity could not be loaded. Check the private IPv4 address and saved pairing."
            address = backend.http.wifi_address(args.wifi_address)
            tls, pin, created = wifi_identity(args.wifi_identity, token)
            wifi = address, tls
            show_wifi_pairing |= created
        refused = "Provision the pinned Proposed Pipeline model and retailer resources first."
        from pipeline.on_device_receipt import load_review_terminology
        from pipeline.proposed.row_repair_runtime import RowRepairRuntime

        reconstruction = RowRepairRuntime.from_files(
            args.runtime_assets / "row_repair_model.json", args.runtime_assets / "retailer_resources.json")
        terminology = load_review_terminology((_ROOT / "resources/receipt_pricecatcher_kl_v1.json").read_bytes())
        refused = "The pinned Python environment or local PP-OCRv6 models could not be loaded."
        provider, _ = configured_backend(application_development=True)
        refused = "The companion could not listen on port 8765. Check the port and the computer's Wi-Fi IPv4 address."
        active = Event()
        active.set()

        def announce(address):
            _announce_ready(address)
            if wifi:
                url = f"https://{wifi[0]}:{backend.http.DEFAULT_PORT}"
                print(f"Wi-Fi companion address  {url}", flush=True)
                if show_wifi_pairing:
                    print(f"Wi-Fi pairing  {url} {pin} {token.decode('ascii')}", flush=True)

        with receipt_service(profiled_receipt_ocr(provider), None, token, attempt_observer=_report_attempt,
                             request_admission=_report_admission, reconstruction=reconstruction,
                             review_terminology=terminology) as service:
            backend.http.serve_bounded(service, active=active.is_set, revoke=active.clear,
                                       on_bound=announce, wifi=wifi)
    except KeyboardInterrupt:
        return 130
    except Exception:
        print(f"LOCAL_PROPOSED_APP_BACKEND_REFUSED {refused}", file=sys.stderr)
        return 2
    print("PANTRYPROOF_COMPANION_STOPPED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

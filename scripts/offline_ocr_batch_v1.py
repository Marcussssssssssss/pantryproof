"""Preflight and batch adapter for the existing conventional OCR subprocess."""

import argparse
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import file_digest, sha256
from importlib.metadata import distribution
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from threading import Event
from time import monotonic, perf_counter_ns


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "config/offline_ocr_batch_runtime_v1.json"
LEGACY_SOURCES = ROOT / "config/offline_ocr_batch_sources_v1.json"
LEGACY_SHA256 = "e923a343d37aac82c80eadb9fc32d6c1c792858c2e9662756488bf2408167d66"
SOURCES = ROOT / "config/offline_ocr_batch_sources_job_v1.json"
DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
IMAGE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", re.ASCII)
SCOPES = {"smoke", "research"}
AUTHORIZATION_SCHEMA = "pantryproof-conventional-offline-smoke-authorization-v1"
APPROVAL_DOMAIN = b"PantryProof conventional offline OCR approval v1\x00"
UTC_SECONDS = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", re.ASCII)
SAFE_INTEGER = 2**53 - 1
APPROVAL_FIELDS = {
    "authorization_id", "authorization_sha256", "approver", "role", "decision",
    "decided_at_utc", "signature_algorithm", "key_id", "signature",
}
ROLES = ("detector", "recognizer")
RECOGNITION_KEYS = {"rec_texts", "rec_scores", "rec_polys"}
PROVIDER_CODES = {
    "CANCELLED", "DEADLINE_EXCEEDED", "INVALID_ADMITTED_IMAGE", "INVALID_ADMITTED_REQUEST",
    "NATIVE_EXECUTOR_BUSY", "NATIVE_TEARDOWN_UNCONFIRMED", "OCR_ENGINE_FAILURE",
    "OCR_SOURCE_BINDING_MISMATCH", "PROCESSOR_UNAVAILABLE",
}


class BatchRefusal(ValueError):
    """Fixed diagnostic category, safe to show without input contents."""


def require(condition, code):
    if not condition:
        raise BatchRefusal(code)


def digest_ok(value):
    return type(value) is str and DIGEST.fullmatch(value) is not None


def file_sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def json_bytes(document):
    return (json.dumps(document, ensure_ascii=False, allow_nan=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode("utf-8")


def utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _unique_object(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "MANIFEST_DUPLICATE_KEY")
    return result


def _unsupported_number(_value):
    raise BatchRefusal("CANONICAL_NUMBER_UNSUPPORTED")


def _canonical_integer(value):
    require(len(value.lstrip("-")) <= 16, "CANONICAL_NUMBER_UNSUPPORTED")
    number = int(value)
    require(-SAFE_INTEGER <= number <= SAFE_INTEGER, "CANONICAL_NUMBER_UNSUPPORTED")
    return number


def _canonical_bytes(value):
    """Compact UTF-8, Unicode code-point key order, original array order, no BOM or LF.

    Strings retain their exact Unicode scalars. Numbers are base-10 integers in
    the signed safe-integer range. Fractions and exponents are unsupported.
    JSON -0 serializes as 0. Booleans and null retain their JSON types.
    """
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                          separators=(",", ":")).encode("utf-8", errors="strict")
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise BatchRefusal("CANONICAL_JSON_INVALID") from None


def _canonical_record(raw):
    try:
        document = json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=_unique_object,
                              parse_int=_canonical_integer, parse_float=_unsupported_number,
                              parse_constant=_unsupported_number)
    except BatchRefusal:
        raise
    except (ValueError, UnicodeError, RecursionError):
        raise BatchRefusal("CANONICAL_JSON_INVALID") from None
    require(type(document) is dict, "CANONICAL_JSON_INVALID")
    return document, _canonical_bytes(document)


def _utc(value, refusal):
    require(type(value) is str and UTC_SECONDS.fullmatch(value), refusal)
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise BatchRefusal(refusal) from None


def _verify_authorization(raw, expected_digest, now, *, schema=AUTHORIZATION_SCHEMA, scope="smoke"):
    document, canonical = _canonical_record(raw)
    require(digest_ok(expected_digest) and sha256(canonical).hexdigest() == expected_digest,
            "AUTHORIZATION_DIGEST_MISMATCH")
    require(set(document) == {"schema", "authorization_id", "scope", "valid_from_utc", "expires_at_utc",
                              "maximum_attempts", "binding", "offline_evidence_sha256"}
            | ({"authority"} if scope == "research" else set())
            and document["schema"] == schema and digest_ok(document["offline_evidence_sha256"])
            and type(document["authorization_id"]) is str and IMAGE_ID.fullmatch(document["authorization_id"])
            and type(document["binding"]) is dict, "AUTHORIZATION_FORMAT_REFUSED")
    require(document["scope"] == scope, "AUTHORIZATION_SCOPE_REFUSED")
    require(type(document["maximum_attempts"]) is int and document["maximum_attempts"] == 1,
            "AUTHORIZATION_ATTEMPT_BUDGET_REFUSED")
    issued = _utc(document["valid_from_utc"], "AUTHORIZATION_TIME_REFUSED")
    expires = _utc(document["expires_at_utc"], "AUTHORIZATION_TIME_REFUSED")
    require(issued <= now < expires, "AUTHORIZATION_TIME_REFUSED")
    return document


@dataclass(frozen=True, slots=True)
class TrustedApprover:
    """Entry from an independently approved roster. Never deserialize from an approval."""

    role: str
    key_id: str
    public_key: bytes


def _verify_approvals(authorization, digest, approvals, roster, now, *, revoked_keys, unusable_signatures,
                      domain=APPROVAL_DOMAIN):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    require(bool(roster), "APPROVAL_TRUST_ANCHOR_UNAVAILABLE")
    require(len({entry.public_key for entry in roster.values()}) == len(roster)
            and len({entry.key_id for entry in roster.values()}) == len(roster), "APPROVAL_TRUST_ROSTER_REFUSED")
    require(digest_ok(digest) and sha256(_canonical_bytes(authorization)).hexdigest() == digest,
            "AUTHORIZATION_DIGEST_MISMATCH")
    issued = _utc(authorization["valid_from_utc"], "AUTHORIZATION_TIME_REFUSED")
    expires = _utc(authorization["expires_at_utc"], "AUTHORIZATION_TIME_REFUSED")
    verified = {}
    for raw in approvals:
        decision, _ = _canonical_record(raw)
        require(set(decision) == APPROVAL_FIELDS and all(type(v) is str for v in decision.values()),
                "APPROVAL_FORMAT_REFUSED")
        name = decision["approver"]
        require(name in roster, "APPROVER_UNKNOWN")
        require(name not in verified, "APPROVAL_DUPLICATE")
        trusted = roster[name]
        require(decision["role"] == trusted.role, "APPROVER_ROLE_REFUSED")
        require(decision["key_id"] == trusted.key_id, "APPROVAL_KEY_UNKNOWN")
        require(trusted.key_id not in revoked_keys, "APPROVAL_KEY_REVOKED")
        require(decision["signature_algorithm"] == "Ed25519", "APPROVAL_ALGORITHM_REFUSED")
        require(decision["authorization_id"] == authorization["authorization_id"]
                and decision["authorization_sha256"] == digest, "APPROVAL_AUTHORIZATION_MISMATCH")
        decided = _utc(decision["decided_at_utc"], "APPROVAL_TIME_REFUSED")
        require(issued <= decided <= now < expires, "APPROVAL_TIME_REFUSED")
        require(decision["decision"] == "APPROVED", "APPROVAL_DECISION_REFUSED")
        signature = decision.pop("signature")
        require(re.fullmatch(r"[0-9a-f]{128}", signature, re.ASCII), "APPROVAL_SIGNATURE_REFUSED")
        signed = domain + _canonical_bytes(decision)
        try:
            value = bytes.fromhex(signature)
            Ed25519PublicKey.from_public_bytes(trusted.public_key).verify(value, signed)
        except (InvalidSignature, ValueError, TypeError):
            raise BatchRefusal("APPROVAL_SIGNATURE_REFUSED") from None
        signature_id = sha256(value).hexdigest()
        require(signature_id not in unusable_signatures, "APPROVAL_REVOKED_OR_USED")
        verified[name] = signature_id
    require(verified.keys() == roster.keys(), "APPROVAL_MISSING")
    return verified


def _verify_smoke_binding(authorization, batch, output, *, synthetic_images, verified_custody_sha256):
    """Compare against preflight and independently verified provenance, not self-asserted file lists."""
    report = batch.report
    require(report["scope"] == authorization["scope"] == "smoke", "AUTHORIZATION_SCOPE_REFUSED")
    observed = [{"image_id": row["image_id"], "source_sha256": row["original"]["sha256"],
                 "png_sha256": row["processed_png"]["sha256"]} for row in report["images"]]
    require(observed == synthetic_images and bool(observed), "SYNTHETIC_PROVENANCE_REFUSED")
    require(digest_ok(verified_custody_sha256), "PRIVATE_CUSTODY_REFUSED")
    path = Path(output)
    parent = _local_path(str(path.parent), directory=True, code="PRIVATE_OUTPUT_REFUSED")
    require(path == parent / path.name and path.is_absolute() and path.name
            and not parent.is_relative_to(ROOT)
            and not any((ancestor / ".git").exists() for ancestor in (parent, *parent.parents)), "PRIVATE_OUTPUT_REFUSED")
    require(authorization["binding"].get("output_directory") == str(path), "PRIVATE_OUTPUT_REFUSED")

    input_pin = report["input_manifest"]
    input_path = Path(input_pin["path"])
    require(file_sha(input_path) == input_pin["sha256"], "INPUT_MANIFEST_MISMATCH")
    expected = {
        "input_manifest": {**input_pin, "length": input_path.stat().st_size},
        "source_manifest": report["source_manifest"], "environment": report["environment"],
        "images": report["images"],
        "paths": [{"image_id": i.image_id, "source": str(i.source), "png": str(i.png)} for i in batch.images],
        "output_directory": str(path), "custody_sha256": verified_custody_sha256,
    }
    # Canonical comparison also distinguishes JSON false/true from integers.
    require(_canonical_bytes(authorization["binding"]) == _canonical_bytes(expected), "BATCH_BINDING_REFUSED")
    require(_source_manifest(report["source_manifest"]["sha256"]) == report["source_manifest"], "SOURCE_PIN_MISMATCH")
    environment = report["environment"]
    current = _verify_environment(environment["configuration"]["path"],
                                  environment["models"]["detector"]["installed_directory"],
                                  environment["models"]["recognizer"]["installed_directory"])
    require(_canonical_bytes(current) == _canonical_bytes(environment), "ENVIRONMENT_IDENTITY_CHANGED")


def _credential_free():
    # Inspect names only. Never read a credential value.
    require(all(name.upper() != "PANTRYPROOF_RECEIPT_TOKEN" for name in os.environ), "CREDENTIAL_ENVIRONMENT_REFUSED")


def _verify_offline_observation(*, approved_evidence_sha256, verified_evidence_sha256, isolated, listener, network_attempt):
    """Accept only a verified physical-offline evidence reference plus live observations."""
    require(digest_ok(approved_evidence_sha256) and verified_evidence_sha256 == approved_evidence_sha256,
            "OFFLINE_EVIDENCE_REFUSED")
    _credential_free()
    require(isolated is True and network_attempt is False, "OFFLINE_CONTROL_REFUSED")
    require(listener is False, "OFFLINE_LISTENER_REFUSED")


def _consume_attempt(directory, authorization_id, digest, approvals):
    """Call only after verification, in the independently verified custody directory."""
    require(type(authorization_id) is str and IMAGE_ID.fullmatch(authorization_id) and digest_ok(digest)
            and bool(approvals), "ATTEMPT_IDENTITY_REFUSED")
    marker = directory / (authorization_id + ".consumed.json")
    payload = json_bytes({"authorization_id": authorization_id, "authorization_sha256": digest,
                          "approval_signatures": approvals, "consumed_at_utc": utc_now()})
    try:
        with marker.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        raise BatchRefusal("AUTHORIZATION_ALREADY_CONSUMED") from None
    except OSError:
        raise BatchRefusal("ATTEMPT_MARKER_UNCONFIRMED") from None
    return marker


@dataclass(frozen=True, slots=True)
class ExecutionWindow:
    deadline: float
    per_image_seconds: float
    cancel_event: Event

    def check(self):
        require(monotonic() < self.deadline, "DEADLINE_EXCEEDED")
        require(not self.cancel_event.is_set(), "CANCELLED")

    def context(self):
        from pipeline.backend_local_image_receipt_v0 import LocalImageProcessingContextV0

        self.check()
        return LocalImageProcessingContextV0(min(self.deadline, monotonic() + self.per_image_seconds), self.cancel_event)


def _local_path(value, *, directory=False, code="INPUT_FILE_MISSING"):
    require(type(value) is str and value, code)
    path = Path(value)
    require(path.is_absolute() and not path.drive.startswith("\\\\") and not path.is_symlink(), code)
    try:
        resolved = path.resolve(strict=True)
        require(path == resolved and (resolved.is_dir() if directory else resolved.is_file()), code)
    except (OSError, ValueError):
        raise BatchRefusal(code) from None
    return resolved


def _read_manifest(path, digest, code):
    require(digest_ok(digest), code)
    try:
        raw = path.read_bytes()
        require(sha256(raw).hexdigest() == digest, code)
        return json.loads(raw, object_pairs_hook=_unique_object)
    except BatchRefusal:
        raise
    except (OSError, UnicodeError, ValueError):
        raise BatchRefusal(code) from None


def _verify_pin(path, pin, code):
    try:
        require(path.is_file() and path.stat().st_size == pin["length"]
                and file_sha(path) == pin["sha256"], code)
    except OSError:
        raise BatchRefusal(code) from None


def _source_paths():
    legacy = _read_manifest(LEGACY_SOURCES, LEGACY_SHA256, "SOURCE_MANIFEST_MISMATCH")
    return [pin["path"] for pin in legacy["files"]]


def _source_manifest(digest):
    require(digest != LEGACY_SHA256, "SOURCE_MANIFEST_MISMATCH")
    document = _read_manifest(SOURCES, digest, "SOURCE_MANIFEST_MISMATCH")
    require(document.get("schema") == "pantryproof-offline-ocr-batch-sources-v1", "SOURCE_MANIFEST_MISMATCH")
    require([pin["path"] for pin in document["files"]] == _source_paths(), "SOURCE_MANIFEST_MISMATCH")
    for pin in document["files"]:
        path = ROOT / pin["path"]
        require(path.resolve().is_relative_to(ROOT), "SOURCE_PIN_MISMATCH")
        _verify_pin(path, pin, "SOURCE_PIN_MISMATCH")
    return {"path": str(SOURCES), "sha256": digest}


def _runtime(spec):
    require(sys.implementation.name == "cpython" and sys.version_info[:3] == (3, 13, 7)
            and sys.platform == "win32" and platform.machine().lower() == "amd64"
            and sys._is_gil_enabled() and sys.prefix != sys.base_prefix, "RUNTIME_MISMATCH")
    launcher = Path(sys.executable).resolve()
    site = (launcher.parent.parent / "Lib/site-packages").resolve()
    require(site == (Path(sys.prefix) / "Lib/site-packages").resolve() and site.is_dir(), "RUNTIME_MISMATCH")
    versions = {}
    try:
        for name, version in spec["packages"].items():
            installed = distribution(name)
            require(installed.version == version and Path(installed.locate_file("")).resolve() == site,
                    "RUNTIME_MISMATCH")
            versions[name] = installed.version
        base = Path(sys._base_executable).resolve()
        return {
            "host": platform.node(), "python_version": platform.python_version(),
            "python_build": sys.version, "architecture": platform.machine(), "packages": versions,
            "launcher": {"path": str(launcher), "sha256": file_sha(launcher)},
            "base_executable": {"path": str(base), "sha256": file_sha(base)},
            "site_packages": str(site),
        }
    except (OSError, ImportError):
        raise BatchRefusal("RUNTIME_MISMATCH") from None


def _verify_environment(configuration, detector, recognizer):
    spec = json.loads(ASSETS.read_bytes())
    require(spec.get("schema") == "pantryproof-offline-ocr-batch-runtime-v1", "RUNTIME_MANIFEST_INVALID")
    runtime = _runtime(spec)
    configuration = _local_path(configuration, code="CONFIGURATION_MISSING")
    config_pin = spec["configuration"]
    require(configuration == Path(runtime["site_packages"]) / config_pin["installed_site_packages_relative_path"],
            "CONFIGURATION_INSTALLATION_MISMATCH")
    _verify_pin(configuration, config_pin, "CONFIGURATION_PIN_MISMATCH")
    models = {}
    for role, candidate in zip(ROLES, (detector, recognizer), strict=True):
        directory = _local_path(candidate, directory=True, code="MODEL_DIRECTORY_MISSING")
        model = spec["models"][role]
        require(directory.name == model["name"], "MODEL_DIRECTORY_IDENTITY_MISMATCH")
        files = []
        for pin in model["files"]:
            path = _local_path(str(directory / pin["name"]), code="MODEL_FILE_MISSING")
            _verify_pin(path, pin, "MODEL_PIN_MISMATCH")
            files.append({**pin, "path": str(path)})
        models[role] = {"name": model["name"], "installed_directory": str(directory), "files": files}
    return {"runtime": runtime, "configuration": {**spec["configuration"], "path": str(configuration)},
            "cpu": spec["cpu"], "models": models,
            "runtime_manifest": {"path": str(ASSETS), "sha256": file_sha(ASSETS)}}


@dataclass(frozen=True, slots=True)
class InputImage:
    image_id: str
    source: Path
    source_sha256: str
    png: Path
    png_sha256: str


def _inputs(path, digest):
    document = _read_manifest(path, digest, "INPUT_MANIFEST_MISMATCH")
    require(type(document) is dict and set(document) == {"schema", "scope", "images"}
            and document["schema"] == "pantryproof-offline-ocr-batch-input-v1"
            and type(document["scope"]) is str and document["scope"] in SCOPES
            and type(document["images"]) is list and document["images"], "INPUT_MANIFEST_INVALID")
    scope = document["scope"]
    identifiers, paths, files = set(), set(), set()
    images = []
    for row in document["images"]:
        keys = {"image_id", "source_path", "source_sha256"}
        require(type(row) is dict and set(row) in (keys, keys | {"png_path", "png_sha256"}), "INPUT_MANIFEST_INVALID")
        image_id = row["image_id"]
        require(type(image_id) is str and IMAGE_ID.fullmatch(image_id) and digest_ok(row["source_sha256"]),
                "INPUT_MANIFEST_INVALID")
        require(image_id not in identifiers, "DUPLICATE_IMAGE_ID")
        identifiers.add(image_id)
        source = _local_path(row["source_path"])
        png = _local_path(row["png_path"]) if "png_path" in row else source
        png_sha = row.get("png_sha256", row["source_sha256"])
        require(digest_ok(png_sha), "INPUT_MANIFEST_INVALID")
        selected = (source, png) if "png_path" in row else (source,)
        for item in selected:
            info = item.stat()
            identity = (info.st_dev, info.st_ino)
            require(item not in paths and (not info.st_ino or identity not in files), "DUPLICATE_IMAGE_PATH")
            paths.add(item)
            files.add(identity)
        images.append(InputImage(image_id, source, row["source_sha256"], png, png_sha))
    return scope, tuple(images)


def _request_and_binding(image, context):
    from PIL import Image
    from pipeline.backend_local_image_receipt_v0 import LocalImageOcrRequestV0, LocalImageProcessingRefusal
    from pipeline.gate_c_live_source_gate_v0 import check_image_dimensions_v0
    from pipeline.native_local_image_provider_v0 import _prepare_frame
    from pipeline.presentation_v1.local_image_projection_v0 import LocalImagePresentationContextV0
    from pipeline.real_receipt_http_service_v1 import CONTENT_TYPE, MAX_IMAGE_BYTES

    try:
        with image.source.open("rb") as stream:
            size = stream.seek(0, 2)
            stream.seek(0)
            require(file_digest(stream, "sha256").hexdigest() == image.source_sha256, "INPUT_HASH_MISMATCH")
            stream.seek(0)
            with Image.open(stream, formats=("PNG", "JPEG")) as original:
                width, height = original.size
                check_image_dimensions_v0(width, height)
                require(image.png != image.source or original.format == "PNG", "PROCESSING_PNG_REQUIRED")
                original.verify()
        with image.png.open("rb") as stream:
            raw = stream.read(MAX_IMAGE_BYTES + 1)
        require(0 < len(raw) <= MAX_IMAGE_BYTES, "PROCESSING_PNG_SIZE_REFUSED")
        require(sha256(raw).hexdigest() == image.png_sha256, "INPUT_HASH_MISMATCH")
    except BatchRefusal:
        raise
    except FileNotFoundError:
        raise BatchRefusal("INPUT_FILE_MISSING") from None
    except (OSError, ValueError, Image.DecompressionBombError):
        raise BatchRefusal("INPUT_IMAGE_INVALID") from None

    suffix = sha256(image.image_id.encode("ascii")).hexdigest()[:32]
    presentation = LocalImagePresentationContextV0("req-" + suffix, "img-" + suffix, image.image_id, suffix)
    request = LocalImageOcrRequestV0(presentation, CONTENT_TYPE, raw, image.png_sha256, "gat-" + suffix)
    try:
        # The provider uses this same routine. This call records only the binding, not another raster copy on disk.
        binding = _prepare_frame(request, context)[0].binding
    except LocalImageProcessingRefusal as exc:
        code = exc.code if exc.code in {"CANCELLED", "DEADLINE_EXCEEDED"} else "PROCESSING_PNG_INVALID"
        raise BatchRefusal(code) from None
    return request, {
        "image_id": image.image_id,
        "original": {"sha256": image.source_sha256, "byte_length": size, "width": width, "height": height},
        "processed_png": {"sha256": binding.encoded_sha256, "width": binding.width, "height": binding.height},
        "bgr8": {"sha256": binding.bgr8_sha256, "width": binding.width, "height": binding.height},
    }


@dataclass(frozen=True, slots=True)
class Batch:
    images: tuple
    report: dict


def preflight(args):
    source_manifest = _source_manifest(args.source_sha256)
    environment = _verify_environment(args.configuration, args.detector, args.recognizer)
    path = _local_path(args.input, code="INPUT_MANIFEST_MISSING")
    metadata = _read_manifest(path, args.input_sha256, "INPUT_MANIFEST_MISMATCH")
    require(metadata.get("scope") != "research", "AUTHORIZATION_SCOPE_REFUSED")
    scope, images = _inputs(path, args.input_sha256)
    from pipeline.backend_local_image_receipt_v0 import LocalImageProcessingContextV0

    bindings = []
    for image in images:
        context = LocalImageProcessingContextV0(monotonic() + 100, Event())
        bindings.append(_request_and_binding(image, context)[1])
    return Batch(images, {"schema": "pantryproof-offline-ocr-batch-preflight-v1", "status": "PREFLIGHT_PASSED",
                          "scope": scope, "input_manifest": {"path": str(path), "sha256": args.input_sha256},
                          "source_manifest": source_manifest, "environment": environment,
                          "images": bindings, "verified_at_utc": utc_now()})


def _authorization(batch):
    # The verification primitives above have no approved roster or live custody
    # and isolation authority. Generated job verification supplies no live grant.
    require(batch.report["scope"] == "smoke", "AUTHORIZATION_SCOPE_REFUSED")
    raise BatchRefusal("OFFLINE_BATCH_AUTHORIZATION_UNAVAILABLE")


def _provider(environment, scratch, research=None):
    from pipeline.subprocess_ocr_provider import SubprocessOcrProvider

    provider = SubprocessOcrProvider
    if research is not None:
        from pipeline.backend_local_image_receipt_v0 import LocalImageProcessingRefusal

        profile = research["processing_profile_reference"]
        expected = {_research_image_id(row["image_id"]): row for row in research["images"]
                    if row["processed_png"] is not None}

        class BoundResearchProvider(SubprocessOcrProvider):
            def _run(self, frame, context, workspace):
                observed = frame.binding
                row = expected.get(observed.image_id)
                if row is None or (
                    frame.preparation_profile, observed.encoded_sha256, observed.bgr8_sha256,
                    observed.width, observed.height, len(frame.packed_bgr8)
                ) != (
                    profile, row["processed_png"]["sha256"], row["bgr8"]["sha256"],
                    row["bgr8"]["width"], row["bgr8"]["height"], row["bgr8"]["byte_length"]
                ):
                    raise LocalImageProcessingRefusal("OCR_SOURCE_BINDING_MISMATCH")
                return super()._run(frame, context, workspace)

        provider = BoundResearchProvider
    models = environment["models"]
    return provider(environment["configuration"]["path"], models["detector"]["installed_directory"],
                    models["recognizer"]["installed_directory"], scratch_dir=scratch, batch_job=True)


def _recognition(provider, request, binding, context):
    from pipeline.backend_local_image_receipt_v0 import LocalImageProcessingRefusal, RetainedLocalImageRecognitionV0, _snapshot_payload

    try:
        response = provider(request, context)
    except LocalImageProcessingRefusal as exc:
        raise BatchRefusal(exc.code if exc.code in PROVIDER_CODES else "PROVIDER_REFUSED") from None
    except Exception:
        raise BatchRefusal("OCR_EXECUTION_FAILED") from None
    png = binding["processed_png"]
    require(type(response) is RetainedLocalImageRecognitionV0 and response.request is request
            and response.image_sha256 == png["sha256"] and (response.width, response.height) == (png["width"], png["height"]),
            "OCR_SOURCE_BINDING_MISMATCH")
    require(type(response.payload) is dict and set(response.payload) == RECOGNITION_KEYS
            and all(response.payload[key] is not None for key in RECOGNITION_KEYS), "RECOGNITION_FIELDS_INVALID")
    try:
        result = _snapshot_payload(response)
        require(all(3 <= len(polygon) <= 8 for polygon in result["rec_polys"]), "RECOGNITION_INVALID")
        return result
    except (TypeError, ValueError):
        raise BatchRefusal("RECOGNITION_INVALID") from None


def _new_output(value):
    path = Path(value)
    parent = _local_path(str(path.parent), directory=True, code="PRIVATE_OUTPUT_REFUSED")
    require(path.is_absolute() and path.name and not parent.is_relative_to(ROOT)
            and not any((ancestor / ".git").exists() for ancestor in (parent, *parent.parents)), "PRIVATE_OUTPUT_REFUSED")
    try:
        path.mkdir()
    except OSError:
        raise BatchRefusal("PRIVATE_OUTPUT_REFUSED") from None
    return path


def _write(path, document):
    with path.open("xb") as stream:
        stream.write(json_bytes(document))


def _execute(batch, output, *, research=None):
    # Admission must enclose the entire batch. It must provide per-image
    # verified deadlines/cancellation, and recheck host isolation on return.
    admission = _authorization(batch) if research is None else nullcontext(research[0])
    bind = _request_and_binding if research is None else research[1]
    with admission as grant:
        from pipeline.backend_local_image_receipt_v0 import LocalImageProcessingRefusal, _checkpoint

        _credential_free()
        out = _new_output(output)
        manifest = batch.report
        _write(out / "preflight.json", manifest)
        scratch = out / "scratch"
        scratch.mkdir()
        payload_path = out / "recognition.jsonl"
        completed = 0
        halted = None
        try:
            with payload_path.open("xb") as stream:
                try:
                    provider = (_provider(manifest["environment"], scratch) if research is None else
                                _provider(manifest["environment"], scratch, manifest))
                except Exception:
                    halted = "OCR_PROVIDER_SETUP_FAILED"
                setup_failure = halted is not None
                for image, approved in zip(batch.images, manifest["images"], strict=True):
                    row = {**approved, "environment": manifest["environment"], "source_manifest": manifest["source_manifest"],
                           "timestamp_utc": utc_now(), "status": "NOT_RUN", "error": halted,
                           "duration_ns": None, "recognition": None}
                    if research is not None and approved["preparation_error"] is not None:
                        row.update(status="UNAVAILABLE", error=approved["preparation_error"])
                        stream.write(json_bytes(row))
                        stream.flush()
                        os.fsync(stream.fileno())
                        continue
                    if setup_failure:
                        row["status"] = "FAILED"
                        setup_failure = False
                    if halted is None:
                        started = None
                        try:
                            grant.check()
                            context = grant.context()
                            request, observed = bind(image, context)
                            require(observed == approved, "INPUT_BINDING_CHANGED")
                            _checkpoint(context)
                            started = perf_counter_ns()
                            result = _recognition(provider, request, observed, context)
                            _checkpoint(context)
                            grant.check()
                            try:
                                clean = not any(scratch.iterdir())
                            except OSError:
                                clean = False
                            require(clean, "NATIVE_TEARDOWN_UNCONFIRMED")
                            _checkpoint(context)
                            row.update(status="COMPLETED", recognition=result)
                            completed += 1
                        except BatchRefusal as exc:
                            halted = str(exc)
                            row.update(status="FAILED", error=halted)
                        except LocalImageProcessingRefusal as exc:
                            halted = exc.code if exc.code in PROVIDER_CODES else "PROVIDER_REFUSED"
                            if research is not None and research[0].reason and halted != "NATIVE_TEARDOWN_UNCONFIRMED":
                                halted = research[0].reason
                            row.update(status="FAILED", error=halted)
                        except KeyboardInterrupt:
                            if research is None:
                                raise
                            halted = "CANCELLED"
                            row.update(status="FAILED", error=halted)
                        finally:
                            if started is not None:
                                row["duration_ns"] = perf_counter_ns() - started
                        if halted:
                            try:
                                residue = any(scratch.iterdir())
                            except OSError:
                                residue = True
                            if residue:
                                halted = "NATIVE_TEARDOWN_UNCONFIRMED"
                                row.update(status="FAILED", recognition=None, error=halted)
                    stream.write(json_bytes(row))
                    if research is not None:
                        stream.flush()
                        os.fsync(stream.fileno())
        finally:
            try:
                scratch.rmdir()
            except OSError:
                halted = "NATIVE_TEARDOWN_UNCONFIRMED"
            if payload_path.is_file():
                _write(out / "summary.json", {"schema": "pantryproof-offline-ocr-batch-summary-v1",
                    "scope": manifest["scope"], "timestamp_utc": utc_now(), "total": len(batch.images),
                    "completed": completed, "status": "COMPLETED" if completed == len(batch.images) and not halted else "INCOMPLETE",
                    "halt_reason": halted, "scratch_absent": not scratch.exists(),
                    "recognition_sha256": file_sha(payload_path), "preflight_sha256": file_sha(out / "preflight.json")})
        return 0 if completed == len(batch.images) and not halted else 2




RESEARCH_PREPARATION = "pantryproof-research-original-access-v1"
RESEARCH_ACQUISITION = "pantryproof-research-common-ocr-authorization-v1"
RESEARCH_DOMAINS = {
    RESEARCH_PREPARATION: b"PantryProof research original access v1\0",
    RESEARCH_ACQUISITION: b"PantryProof research OCR acquisition v1\0",
}
RESEARCH_PROFILE = "median-stretch-bgr8-v1"
RESEARCH_TRUST = Path(r"C:\ProgramData\PantryProof\Research03\trust.json")
SYSTEM_POWERSHELL = Path(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe")
_RESEARCH_ORIGINAL_LIMIT = 32 * 1024 * 1024
_RESEARCH_PNG_LIMIT = 4 * 1024 * 1024
_RESEARCH_COMMON_KEYS = {
    "dataset_id", "cohort_id", "partition_id", "eligibility", "exclusions", "consent_reference",
    "custody_reference", "operator_sid", "host", "source_manifest", "environment", "profile",
    "transform_reference", "decoder_encoder_evidence", "input_root", "output_directory",
    "approved_formats", "roster", "offline_evidence",
}
_RESEARCH_ACQUISITION_KEYS = {"input_manifest", "preparation_authorization_sha256",
                              "overall_seconds", "per_image_seconds"}


def _research_path(raw, *, local_root=None):
    """Check every filesystem ancestor before acting on a signed local path."""
    require(type(raw) is str, "RESEARCH_PATH_REFUSED")
    path = Path(raw)
    require(bool(path.drive) and path.is_absolute() and not path.drive.startswith("\\\\")
            and not any(part in (".", "..") or ":" in part for part in path.parts[1:]),
            "RESEARCH_PATH_REFUSED")
    require(local_root is None or path.is_relative_to(local_root), "RESEARCH_CUSTODY_REFUSED")
    try:
        for ancestor in reversed(path.parents):
            require(not getattr(ancestor.lstat(), "st_file_attributes", 0) & 0x400,
                    "RESEARCH_REPARSE_POINT_REFUSED")
        if path.exists() or path.is_symlink():
            require(not getattr(path.lstat(), "st_file_attributes", 0) & 0x400, "RESEARCH_REPARSE_POINT_REFUSED")
    except OSError:
        raise BatchRefusal("RESEARCH_PATH_REFUSED") from None
    return path


def _verified_research_file(raw_path, pin, root, limit, seen=None):
    path = _research_path(raw_path, local_root=root)
    require(type(pin["length"]) is int and 0 < pin["length"] <= limit and digest_ok(pin["sha256"]),
            "RESEARCH_FILE_PIN_REFUSED")
    try:
        info = path.stat()
        require(info.st_nlink == 1 and info.st_size == pin["length"], "RESEARCH_FILE_IDENTITY_REFUSED")
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            identity = (opened.st_dev, opened.st_ino)
            require(identity == (info.st_dev, info.st_ino) and opened.st_nlink == 1
                    and opened.st_size == pin["length"], "RESEARCH_FILE_IDENTITY_REFUSED")
            if os.name == "nt":
                import ctypes
                from ctypes import wintypes
                import msvcrt
                final_name = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
                final_name.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
                final_name.restype = wintypes.DWORD
                observed = ctypes.create_unicode_buffer(32768)
                size = final_name(msvcrt.get_osfhandle(stream.fileno()), observed, len(observed), 0)
                require(0 < size < len(observed) and observed.value.startswith("\\\\?\\")
                        and Path(observed.value[4:]) == path, "RESEARCH_FILE_IDENTITY_REFUSED")
            if seen is not None:
                require(identity not in seen, "DUPLICATE_IMAGE_PATH")
                seen.add(identity)
            data = stream.read(pin["length"] + 1)
    except OSError:
        raise BatchRefusal("RESEARCH_FILE_IDENTITY_REFUSED") from None
    require(len(data) == pin["length"] and sha256(data).hexdigest() == pin["sha256"], "RESEARCH_FILE_PIN_REFUSED")
    return data


def _fixed_research_trust():
    """Read an independently provisioned, administrator-owned local trust policy."""
    path = _research_path(str(RESEARCH_TRUST))
    require(sys.platform == "win32" and path.is_file(), "RESEARCH_TRUST_UNAVAILABLE")
    # The request cannot select the trust file, ACL checker, operator, or observer.
    # Only SYSTEM and administrators may modify the policy or its containing roots.
    check = r"""
$ErrorActionPreference = 'Stop'
$approved = 'S-1-5-18','S-1-5-32-544'
foreach ($p in 'C:\ProgramData\PantryProof','C:\ProgramData\PantryProof\Research03',
               'C:\ProgramData\PantryProof\Research03\trust.json',
               'C:\ProgramData\PantryProof\Research03\observer.exe') {
    $acl = Get-Acl -LiteralPath $p
    if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $approved) { exit 2 }
    foreach ($r in $acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {
        if ($r.AccessControlType -eq 'Allow' -and $r.IdentityReference.Value -notin $approved -and
            ([int]$r.FileSystemRights -band 0xD0156) -ne 0) { exit 2 }
    }
}
[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
"""
    try:
        result = subprocess.run([str(SYSTEM_POWERSHELL), "-NoProfile", "-NonInteractive", "-Command", check],
                                capture_output=True, timeout=4, check=True, text=True)
        operator = result.stdout.strip()
        document = _read_manifest(path, file_sha(path), "RESEARCH_TRUST_REFUSED")
    except (OSError, subprocess.SubprocessError):
        raise BatchRefusal("RESEARCH_TRUST_REFUSED") from None
    require(re.fullmatch(r"S-1-[0-9-]+", operator) is not None and
            document["schema"] == "pantryproof-research03-installed-trust-v1", "RESEARCH_TRUST_REFUSED")
    return document, platform.node(), operator


def _research_observation(policy, authorization):
    """Use only the locally provisioned, identity-pinned live observation executable."""
    from secrets import token_hex

    observer = policy["observer"]
    path = _research_path(observer["path"])
    require(path == RESEARCH_TRUST.with_name("observer.exe"), "RESEARCH_OBSERVER_REFUSED")
    _verify_pin(path, observer, "RESEARCH_OBSERVER_REFUSED")
    nonce = token_hex(16)
    try:
        reply = subprocess.run([str(path), "--observe", nonce, authorization["authorization_id"]],
                               capture_output=True, timeout=3, check=True)
        require(len(reply.stdout) <= 8192, "RESEARCH_OBSERVER_REFUSED")
        state = json.loads(reply.stdout, object_pairs_hook=_unique_object)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise BatchRefusal("RESEARCH_OBSERVER_REFUSED") from None
    require(state["nonce"] == nonce and state["authorization_id"] == authorization["authorization_id"],
            "RESEARCH_OBSERVER_REFUSED")
    require(type(state["cancelled"]) is bool, "RESEARCH_OBSERVER_REFUSED")
    require(not state["cancelled"], "CANCELLED")
    _verify_offline_observation(approved_evidence_sha256=authorization["offline_evidence_sha256"],
                                verified_evidence_sha256=state["offline_evidence_sha256"],
                                isolated=state["isolated"], listener=state["listener"],
                                network_attempt=state["network_attempt"])


def _research_membership(binding, policy):
    eligibility = binding["eligibility"]
    document, _ = _canonical_record(_research_metadata(eligibility, policy))
    require(document["dataset_id"] == binding["dataset_id"] and document["dataset_tier"] == "TIER_A",
            "RESEARCH_ELIGIBILITY_REFUSED")
    require(sum(p["partition_id"] == binding["partition_id"] for p in document["partitions"]) == 1,
            "RESEARCH_ELIGIBILITY_REFUSED")
    cohorts = [c for c in document["cohorts"] if c["cohort_id"] == binding["cohort_id"]]
    require(len(cohorts) == 1, "RESEARCH_ELIGIBILITY_REFUSED")
    eligible = set(cohorts[0]["receipt_ids"]) & {r["receipt_id"] for r in document["receipts"]
                                                 if r["partition_id"] == binding["partition_id"]}
    reservations = _read_manifest(ROOT / "data/working/task08/requests/reserved-images.json",
        "a137078f3f8ba0e420e0f7e387e9cec58cc9d052733b99a2780313242ea797ae", "RESEARCH_EXCLUSIONS_REFUSED")
    exclusion_pin = binding["exclusions"]
    excluded, _ = _canonical_record(_research_metadata(exclusion_pin, policy))
    require(type(excluded) is dict and all(type(value) is str for value in excluded.values()),
            "RESEARCH_EXCLUSIONS_REFUSED")
    blocked = set(reservations) | set(reservations.values()) | set(excluded) | set(excluded.values())
    roster = binding["roster"]
    require(type(roster) is list and bool(roster), "RESEARCH_ROSTER_REFUSED")
    identities = [set() for _ in range(4)]
    for row in roster:
        require(type(row) is dict and set(row) == {"image_id", "capture_id", "path", "sha256", "length", "format"}
                and all(type(row[key]) is str and IMAGE_ID.fullmatch(row[key]) for key in ("image_id", "capture_id"))
                and digest_ok(row["sha256"]) and type(row["length"]) is int and 0 < row["length"] <= _RESEARCH_ORIGINAL_LIMIT
                and row["format"] in binding["approved_formats"], "RESEARCH_ROSTER_REFUSED")
        # Pure lexical checks only. Physical file operations begin after data and attempt admission.
        path = Path(row["path"])
        require(path.is_absolute() and path.is_relative_to(Path(binding["input_root"]))
                and not path.drive.startswith("\\\\"), "RESEARCH_CUSTODY_REFUSED")
        for values, value in zip(identities, (row["image_id"], row["capture_id"], row["sha256"], str(path).casefold()), strict=True):
            require(value not in blocked and value not in values, "RESEARCH_EXCLUDED_OR_DUPLICATE")
            values.add(value)
    require(identities[0] == eligible, "RESEARCH_ROSTER_REFUSED")
    require(policy["rosters"].get(binding["dataset_id"], {}).get(binding["cohort_id"], {}).get(binding["partition_id"])
            == sha256(_canonical_bytes(roster)).hexdigest(), "RESEARCH_ROSTER_ORDER_REFUSED")


def _research_metadata(pin, policy):
    root = _research_path(policy["metadata_root"])
    path = _research_path(str(pin["path"]), local_root=root)
    require(path.suffix.casefold() == ".json" and path.is_file() and path.stat().st_size <= 8 * 1024 * 1024,
            "RESEARCH_METADATA_REFUSED")
    raw = path.read_bytes()
    require("length" not in pin or pin["length"] == len(raw), "RESEARCH_METADATA_REFUSED")
    require(digest_ok(pin["sha256"]) and sha256(raw).hexdigest() == pin["sha256"], "RESEARCH_METADATA_REFUSED")
    return raw


def _authorize_research(pin, mode, output):
    _credential_free()
    now = datetime.now(timezone.utc)
    policy, host, operator = _fixed_research_trust()
    metadata_root, original_root = Path(policy["metadata_root"]), Path(policy["input_root"])
    require(not (metadata_root.is_relative_to(original_root) or original_root.is_relative_to(metadata_root)),
            "RESEARCH_CUSTODY_REFUSED")
    envelope, _ = _canonical_record(_research_metadata(pin, policy))
    require(set(envelope) == {"authorization", "approvals"} and type(envelope["approvals"]) is list,
            "RESEARCH_ENVELOPE_REFUSED")
    auth_pin = envelope["authorization"]
    required_pin = {"path", "sha256", "canonical_sha256"}
    require(set(auth_pin) in (required_pin, required_pin | {"length"}), "RESEARCH_ENVELOPE_REFUSED")
    authorization = _verify_authorization(_research_metadata(auth_pin, policy), auth_pin["canonical_sha256"],
                                          now, schema=mode, scope="research")
    binding = authorization["binding"]
    required = _RESEARCH_COMMON_KEYS | ({"derivative_root"} | _RESEARCH_ACQUISITION_KEYS if mode == RESEARCH_ACQUISITION else set())
    require(set(binding) == required and authorization["authority"] == policy["authority"]
            and host.upper() == binding["host"] == policy["host"] == "FACHOLE"
            and operator == binding["operator_sid"] == policy["operator_sid"], "RESEARCH_HOST_OPERATOR_REFUSED")
    require(_utc(policy["valid_from_utc"], "RESEARCH_TRUST_REFUSED") <= now <
            _utc(policy["expires_at_utc"], "RESEARCH_TRUST_REFUSED"), "RESEARCH_TRUST_EXPIRED")
    require(binding["profile"] == RESEARCH_PROFILE and binding["transform_reference"] == policy["transform_reference"]
            and type(binding["approved_formats"]) is list and bool(binding["approved_formats"])
            and set(binding["approved_formats"]) <= {"JPEG", "PNG"}, "RESEARCH_PROFILE_REFUSED")
    require(binding["consent_reference"] == policy["consent_reference"]
            and binding["custody_reference"] == policy["custody_reference"]
            and binding["input_root"] == policy["input_root"]
            and output == binding["output_directory"], "RESEARCH_CUSTODY_REFUSED")
    trust = policy["registry"]
    registry, _ = _canonical_record(_research_metadata(trust, policy))
    require(registry["schema"] == "pantryproof-research03-verified-registry-v1"
            and registry["registry_reference"] == policy["registry_reference"]
            and _utc(registry["valid_from_utc"], "RESEARCH_REGISTRY_REFUSED") <= now <
                _utc(registry["expires_at_utc"], "RESEARCH_REGISTRY_REFUSED")
            and set(registry["owners"]) == {"leng-wei-heng", "tai-yong-xin"}, "RESEARCH_REGISTRY_REFUSED")
    roster = {key: TrustedApprover(value["role"], value["key_id"], bytes.fromhex(value["public_key_hex"]))
              for key, value in registry["owners"].items() if mode in value["scopes"]}
    require(len(roster) == 2, "RESEARCH_REGISTRY_SCOPE_REFUSED")
    approvals = []
    for item in envelope["approvals"]:
        approvals.append(_research_metadata(item, policy))
    signatures = _verify_approvals(authorization, auth_pin["canonical_sha256"], approvals, roster, now,
                                   revoked_keys=set(registry["revoked_keys"]),
                                   unusable_signatures=set(registry["unusable_signatures"]),
                                   domain=RESEARCH_DOMAINS[mode])
    _research_membership(binding, policy)
    out = _research_path(output, local_root=_research_path(policy["output_root"]))
    require(not out.exists() and out.parent.is_dir() and not out.is_relative_to(ROOT), "PRIVATE_OUTPUT_REFUSED")
    source = _source_manifest(binding["source_manifest"]["sha256"])
    environment = binding["environment"]
    observed = _verify_environment(environment["configuration"]["path"], environment["models"]["detector"]["installed_directory"],
                                   environment["models"]["recognizer"]["installed_directory"])
    require(source == binding["source_manifest"] and observed == environment, "ENVIRONMENT_IDENTITY_CHANGED")
    evidence = binding["decoder_encoder_evidence"]
    evidence_path = _research_path(evidence["path"])
    _verify_pin(evidence_path, evidence, "RESEARCH_CODEC_EVIDENCE_REFUSED")
    require(evidence == policy["decoder_encoder_evidence"], "RESEARCH_CODEC_EVIDENCE_REFUSED")
    codec = _read_manifest(evidence_path, evidence["sha256"], "RESEARCH_CODEC_EVIDENCE_REFUSED")
    require(codec["schema"] == "pantryproof-research03-codec-pins-v1" and bool(codec["files"]),
            "RESEARCH_CODEC_EVIDENCE_REFUSED")
    for row in codec["files"]:
        _verify_pin(_research_path(row["path"]), row, "RESEARCH_CODEC_EVIDENCE_REFUSED")
    offline = binding["offline_evidence"]
    require(offline["sha256"] == authorization["offline_evidence_sha256"] == policy["offline_evidence_sha256"],
            "OFFLINE_EVIDENCE_REFUSED")
    _verify_pin(_research_path(offline["path"]), offline, "OFFLINE_EVIDENCE_REFUSED")
    _research_observation(policy, authorization)
    require(datetime.now(timezone.utc) < _utc(authorization["expires_at_utc"], "AUTHORIZATION_TIME_REFUSED"),
            "AUTHORIZATION_TIME_REFUSED")
    return authorization, auth_pin["canonical_sha256"], signatures, policy, out




def _research_image_id(receipt_id):
    return "img-" + sha256(receipt_id.encode("ascii")).hexdigest()[:32]


def _research_png_request(receipt_id, png, png_sha, profile):
    from pipeline.backend_local_image_receipt_v0 import LocalImageOcrRequestV0
    from pipeline.native_local_image_provider_v0 import ProfiledLocalImageOcrRequest, RasterPreparationProfile
    from pipeline.presentation_v1.local_image_projection_v0 import LocalImagePresentationContextV0

    image_id = _research_image_id(receipt_id)
    suffix = image_id.removeprefix("img-")
    presentation = LocalImagePresentationContextV0("req-" + suffix, image_id, receipt_id, suffix)
    args = (presentation, "image/png", png, png_sha, "gat-" + suffix)
    selected = RasterPreparationProfile(profile)
    if selected is RasterPreparationProfile.WHITE_BGR8_V0:
        return LocalImageOcrRequestV0(*args)
    return ProfiledLocalImageOcrRequest(*args, selected)


def _prepare_research_raster(raw, row, context, *, profile="white-bgr8-v0"):
    from PIL import Image, ImageOps
    from pipeline.gate_c_live_source_gate_v0 import check_image_dimensions_v0
    from pipeline.native_local_image_provider_v0 import _prepare_frame

    def png_bytes(image):
        with BytesIO() as stream:
            image.save(stream, format="PNG", optimize=False, compress_level=6)
            return stream.getvalue()

    with Image.open(BytesIO(raw), formats=(row["format"],)) as source:
        width, height = source.size
        check_image_dimensions_v0(width, height)
        supported = {"RGB", "L"} if row["format"] == "JPEG" else {"RGB", "L", "RGBA", "LA", "P"}
        orientation = source.getexif().get(274, 1)
        require(source.format == row["format"] and source.mode in supported and
                not source.info.get("icc_profile") and getattr(source, "n_frames", 1) == 1
                and type(orientation) is int and 1 <= orientation <= 8, "RESEARCH_ORIGINAL_FORMAT_REFUSED")
        with ImageOps.exif_transpose(source) as oriented:
            oriented_width, oriented_height = oriented.size
            with oriented.convert("RGBA") as rgba:
                image = Image.new("RGB", oriented.size, "white")
                image.paste(rgba, (0, 0), rgba.getchannel("A"))
    # Affine transform on pixel edges: (a*x+b*y+c, d*x+e*y+f).
    transforms = ((1, 0, 0, 0, 1, 0), (-1, 0, width, 0, 1, 0),
                  (-1, 0, width, 0, -1, height), (1, 0, 0, 0, -1, height),
                  (0, 1, 0, 1, 0, 0), (0, -1, height, 1, 0, 0),
                  (0, -1, height, -1, 0, width), (0, 1, 0, -1, 0, width))
    resize = []
    with image:
        for limit in (1600, 1200):
            image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
            resize.append([image.width, image.height])
            png = png_bytes(image)
            if len(png) <= _RESEARCH_PNG_LIMIT:
                break
        else:
            raise BatchRefusal("PROCESSING_PNG_SIZE_REFUSED")
    png_sha = sha256(png).hexdigest()
    request = _research_png_request(row["image_id"], png, png_sha, profile)
    frame, _, _ = _prepare_frame(request, context)
    binding = frame.binding
    geometry = {
        "original_dimensions": [width, height], "exif_orientation": orientation,
        "coordinate_convention": "PIXEL_EDGES_ZERO_BASED",
        "original_to_oriented_affine": list(transforms[orientation - 1]),
        "oriented_dimensions": [oriented_width, oriented_height], "resize_dimensions": resize,
        "scale_x": [binding.width, oriented_width], "scale_y": [binding.height, oriented_height],
        "polygon_frame": "PROCESSING_PNG_BGR8", "crop": None,
    }
    return png, {
        "image_id": row["image_id"], "capture_id": row["capture_id"],
        "original": {"sha256": row["sha256"], "byte_length": len(raw), "width": width, "height": height},
        "processed_png": {"sha256": png_sha, "byte_length": len(png), "width": binding.width, "height": binding.height},
        "bgr8": {"sha256": binding.bgr8_sha256, "width": binding.width, "height": binding.height,
                 "byte_length": 3 * binding.width * binding.height},
        "geometry": geometry, "preparation_error": None,
    }


def _research_marker(policy, authorization, canonical, signatures):
    directory = _research_path(policy["consumption_root"])
    require(directory.is_dir() and not directory.is_relative_to(ROOT), "RESEARCH_CONSUMPTION_CUSTODY_REFUSED")
    return _consume_attempt(directory, authorization["authorization_id"], canonical, signatures)


def _research_prepare(pin, target):
    from PIL import Image, __version__ as pillow_version
    from pipeline.backend_local_image_receipt_v0 import LocalImageProcessingRefusal

    authorization, canonical, signatures, policy, output = _authorize_research(pin, RESEARCH_PREPARATION, target)
    require(pillow_version == "12.3.0", "RESEARCH_CODEC_EVIDENCE_REFUSED")
    marker = _research_marker(policy, authorization, canonical, signatures)
    output = _new_output(str(output))
    binding = authorization["binding"]
    expire = _utc(authorization["expires_at_utc"], "AUTHORIZATION_TIME_REFUSED")
    window = ExecutionWindow(monotonic() + (expire - datetime.now(timezone.utc)).total_seconds(), 100.0, Event())
    rows = []
    seen = set()
    for ordinal, row in enumerate(binding["roster"], 1):
        window.check()
        _research_observation(policy, authorization)
        try:
            raw = _verified_research_file(row["path"], row, Path(binding["input_root"]), _RESEARCH_ORIGINAL_LIMIT, seen)
            png, raster = _prepare_research_raster(raw, row, window.context(), profile=binding["profile"])
        except (BatchRefusal, OSError, ValueError, Image.DecompressionBombError, LocalImageProcessingRefusal) as exc:
            if isinstance(exc, BatchRefusal) and str(exc) in {
                "DUPLICATE_IMAGE_PATH", "RESEARCH_REPARSE_POINT_REFUSED", "RESEARCH_FILE_PIN_REFUSED",
                "RESEARCH_FILE_IDENTITY_REFUSED", "RESEARCH_CUSTODY_REFUSED", "RESEARCH_PATH_REFUSED",
            }:
                raise
            code = str(exc) if isinstance(exc, BatchRefusal) else "RESEARCH_RASTER_PREPARATION_REFUSED"
            raster = {"image_id": row["image_id"], "capture_id": row["capture_id"],
                      "original": {"sha256": row["sha256"], "byte_length": row["length"]},
                      "processed_png": None, "bgr8": None, "geometry": None, "preparation_error": code}
        window.check()
        _research_observation(policy, authorization)
        png_path = None
        if raster["processed_png"] is not None:
            png_path = output / f"processing-{ordinal:06}.png"
            with png_path.open("xb") as stream:
                stream.write(png)
        rows.append({"png_path": None if png_path is None else str(png_path), "binding": raster})
    publication = {
        "schema": "pantryproof-research03-batch-input-v1", "scope": "research",
        "preparation_authorization_sha256": canonical, "preparation_consumed_sha256": file_sha(marker),
        "transform_reference": binding["transform_reference"], "software": binding["environment"],
        "processing_profile_reference": binding["profile"],
        "decoder_encoder_evidence": binding["decoder_encoder_evidence"], "images": rows,
    }
    _write(output / "research-input.json", publication)
    print("RESEARCH_RASTER_PREPARATION_RECORDED", file_sha(output / "research-input.json"))
    return 0


class _ResearchWindow:
    def __init__(self, policy, authorization, window):
        self.policy = policy
        self.authorization = authorization
        self.window = window
        self.reason = None
        self.next_check = 0.0

    def check(self):
        require(self.reason is None, self.reason)
        self.window.check()
        _research_observation(self.policy, self.authorization)
        self.window.check()
        self.next_check = monotonic() + 0.5

    def is_set(self):
        if self.reason is None and monotonic() >= self.next_check:
            try:
                self.check()
            except BatchRefusal as exc:
                self.reason = str(exc)
        return self.reason is not None

    def context(self):
        from dataclasses import replace
        return replace(self.window.context(), cancel_event=self)


def _research_acquisition(args, envelope):
    authorization, canonical, signatures, policy, output = _authorize_research(envelope, RESEARCH_ACQUISITION, args.out)
    binding = authorization["binding"]
    environment = binding["environment"]
    require(args.input == binding["input_manifest"]["path"] and args.input_sha256 == binding["input_manifest"]["sha256"]
            and args.source_sha256 == binding["source_manifest"]["sha256"]
            and (args.configuration, args.detector, args.recognizer) ==
                (environment["configuration"]["path"], environment["models"]["detector"]["installed_directory"],
                 environment["models"]["recognizer"]["installed_directory"]), "RESEARCH_ACQUISITION_ARGUMENT_REFUSED")
    require(type(binding["overall_seconds"]) is int and type(binding["per_image_seconds"]) is int
            and binding["overall_seconds"] >= binding["per_image_seconds"] > 20,
            "RESEARCH_DEADLINE_REFUSED")
    derivative_root = _research_path(binding["derivative_root"], local_root=_research_path(policy["output_root"]))
    require(derivative_root.is_dir() and derivative_root != output, "RESEARCH_CUSTODY_REFUSED")
    path = _research_path(args.input, local_root=derivative_root)
    _verify_pin(path, binding["input_manifest"], "INPUT_MANIFEST_MISMATCH")
    inputs = _read_manifest(path, args.input_sha256, "INPUT_MANIFEST_MISMATCH")
    require(inputs["schema"] == "pantryproof-research03-batch-input-v1" and inputs["scope"] == "research"
            and inputs["preparation_authorization_sha256"] == binding["preparation_authorization_sha256"]
            and digest_ok(inputs["preparation_consumed_sha256"])
            and inputs.get("processing_profile_reference") == binding["profile"]
            and inputs["transform_reference"] == binding["transform_reference"]
            and inputs["decoder_encoder_evidence"] == binding["decoder_encoder_evidence"]
            and inputs["software"] == environment, "RESEARCH_PREPARATION_BINDING_REFUSED")
    manifest_images = []
    rows = []
    for original, item in zip(binding["roster"], inputs["images"], strict=True):
        raster = item["binding"]
        require(raster["image_id"] == original["image_id"] and raster["capture_id"] == original["capture_id"]
                and raster["original"]["sha256"] == original["sha256"]
                and raster["original"]["byte_length"] == original["length"], "RESEARCH_PREPARATION_BINDING_REFUSED")
        if raster["preparation_error"] is None:
            candidate = Path(item["png_path"])
            require(candidate.is_absolute() and candidate.is_relative_to(derivative_root), "RESEARCH_CUSTODY_REFUSED")
            png = raster["processed_png"]
            bgr = raster["bgr8"]
            require(digest_ok(png["sha256"]) and digest_ok(bgr["sha256"])
                    and 0 < png["byte_length"] <= _RESEARCH_PNG_LIMIT
                    and all(type(png[k]) is int and 0 < png[k] == bgr[k] <= 1600 for k in ("width", "height"))
                    and bgr["byte_length"] == 3 * png["width"] * png["height"] and raster["geometry"],
                    "RESEARCH_PREPARATION_BINDING_REFUSED")
        else:
            require(all(raster[k] is None for k in ("processed_png", "bgr8", "geometry")) and item["png_path"] is None,
                    "RESEARCH_PREPARATION_BINDING_REFUSED")
        rows.append((original, item))
        manifest_images.append(raster)
    expire = _utc(authorization["expires_at_utc"], "AUTHORIZATION_TIME_REFUSED")
    seconds = min(binding["overall_seconds"], (expire - datetime.now(timezone.utc)).total_seconds())
    require(seconds > 20, "RESEARCH_DEADLINE_REFUSED")
    grant = _ResearchWindow(policy, authorization, ExecutionWindow(monotonic() + seconds, binding["per_image_seconds"], Event()))
    grant.check()
    marker = _research_marker(policy, authorization, canonical, signatures)
    report = {
        "schema": "pantryproof-offline-ocr-batch-preflight-v1", "scope": "research",
        "source_manifest": binding["source_manifest"], "environment": environment, "images": manifest_images,
        "processing_profile_reference": binding["profile"], "input_manifest": binding["input_manifest"],
        "acquisition": {"authorization_id": authorization["authorization_id"], "authorization_sha256": canonical,
                        "consumed_sha256": file_sha(marker), "receipt_ids": [o["image_id"] for o, _ in rows]},
    }
    seen = set()

    def verify(original_and_item, context):
        original, item = original_and_item
        raster = item["binding"]
        _verified_research_file(original["path"], original, Path(binding["input_root"]), _RESEARCH_ORIGINAL_LIMIT, seen)
        pin = raster["processed_png"]
        png = _verified_research_file(item["png_path"], {"length": pin["byte_length"], "sha256": pin["sha256"]},
                                      derivative_root, _RESEARCH_PNG_LIMIT, seen)
        # The provider recomputes from the verified PNG. Its bound dispatch
        # checks the prepared frame before sending any bytes to the worker.
        return _research_png_request(original["image_id"], png, pin["sha256"], binding["profile"]), raster

    return _execute(Batch(tuple(rows), report), str(output), research=(grant, verify))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preflight", "run", "prepare-research-inputs"))
    parser.add_argument("--request")
    parser.add_argument("--sha256")
    parser.add_argument("--research-admission")
    parser.add_argument("--research-admission-sha256")
    for flag in ("input", "input-sha256", "source-sha256", "configuration", "detector", "recognizer", "out"):
        parser.add_argument("--" + flag)
    args = parser.parse_args(argv)
    try:
        if args.mode == "prepare-research-inputs":
            require(args.request and digest_ok(args.sha256) and args.out and
                    not args.research_admission and not args.research_admission_sha256, "RESEARCH_ARGUMENT_REFUSED")
            return _research_prepare({"path": Path(args.request), "sha256": args.sha256}, args.out)
        require(all(getattr(args, flag) for flag in ("input", "input_sha256", "source_sha256", "configuration",
                                                    "detector", "recognizer", "out")), "BATCH_ARGUMENT_REFUSED")
        if args.research_admission or args.research_admission_sha256:
            require(args.mode == "run" and args.research_admission and digest_ok(args.research_admission_sha256),
                    "RESEARCH_ARGUMENT_REFUSED")
            return _research_acquisition(args, {"path": Path(args.research_admission),
                                                "sha256": args.research_admission_sha256})
        batch = preflight(args)
        if args.mode == "run":
            return _execute(batch, args.out)
        report_path = _new_output(args.out) / "preflight.json"
        _write(report_path, batch.report)
        print("PREFLIGHT_PASSED", file_sha(report_path))
        return 0
    except BatchRefusal as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception:
        print("BATCH_OPERATION_FAILED", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

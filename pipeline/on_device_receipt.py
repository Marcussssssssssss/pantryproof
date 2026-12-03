"""Run the application receipt pipeline over OCR results produced in the Android process."""

from base64 import b64decode
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
from struct import unpack_from
from threading import Event, Lock
from time import monotonic

from pipeline import backend_local_image_receipt_v0 as backend
from pipeline import gate_c_live_source_gate_v0 as gate
from pipeline.operational_receipt_method_v1 import (
    METHOD_ID, OperationalReceiptMethodV1, decode_frozen_receipt_verification,
)
from pipeline.proposed.receipt_correction_v1 import ReceiptMethodConfig
from pipeline.proposed.receipt_resources_v1 import PriceDiscrepancyRule, decode_receipt_resources


_PROFILE_SHA256 = "2b0b81d85107b068c88ed05caae3f69a82fe546b378e44514805a439b8d7aaaf"
_RESOURCE_PATH = "resources/receipt_pricecatcher_kl_v1.json"
_TERMINOLOGY_SHA256 = "47f224c9a020cfa31f5692f3289f14e5080638ab777a2683900ca3beda18dda6"
_MAX_PROFILE_BYTES = 65_536
_MAX_RESOURCE_BYTES = 65_536
_MAX_RECOGNITION_JSON = 512 * 1024
_PROCESSING_LOCK = Lock()


def _decode_asset(value: str, maximum: int) -> bytes:
    if type(value) is not str or not 0 < len(value) <= 4 * ((maximum + 2) // 3):
        raise ValueError("Invalid receipt input encoding.")
    try:
        decoded = b64decode(value, validate=True)
    except ValueError:
        raise ValueError("Invalid receipt input encoding.") from None
    if not 0 < len(decoded) <= maximum:
        raise ValueError("Invalid receipt input encoding.")
    return decoded


def _load_application_method(profile: bytes, resources: bytes) -> OperationalReceiptMethodV1:
    if (
        type(profile) is not bytes or not 0 < len(profile) <= _MAX_PROFILE_BYTES
        or sha256(profile).hexdigest() != _PROFILE_SHA256
    ):
        raise ValueError("Application receipt profile identity refused.")
    packet = json.loads(profile)["receipt_method"]
    snapshot = packet["resource_snapshot"]
    if (
        packet["method_id"] != METHOD_ID or snapshot["path"] != _RESOURCE_PATH
        or type(resources) is not bytes or len(resources) != snapshot["length"]
        or sha256(resources).hexdigest() != snapshot["sha256"]
    ):
        raise ValueError("Application receipt resources identity refused.")

    price_rule = packet["price_rule"]
    rule = PriceDiscrepancyRule(price_rule["rule_id"], Decimal(price_rule["relative_tolerance"]))
    config = packet["correction_config"]
    return OperationalReceiptMethodV1(
        sha256(json.dumps(packet, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest(),
        decode_receipt_resources(resources, discrepancy_rule=rule),
        packet["region"],
        ReceiptMethodConfig(**{**config, "confidence_floor": Decimal(config["confidence_floor"])}),
        decode_frozen_receipt_verification(packet["verification"]),
    )


def load_review_terminology(raw: bytes):
    if sha256(raw).hexdigest() != _TERMINOLOGY_SHA256:
        raise ValueError("Application terminology identity refused.")
    return decode_receipt_resources(raw, discrepancy_rule=None).terminology


def _unique_members(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate recognition field.")
    return result


def _invalid_constant(_value: str) -> None:
    raise ValueError("Invalid recognition number.")


def _bound_recognition(png: bytes, recognition_json: str) -> tuple[int, int, str, dict]:
    if (
        type(png) is not bytes or not 0 < len(png) <= backend.MAX_IMAGE_BYTES
        or not backend._within_admitted_png_dimensions(png)
    ):
        raise ValueError("Invalid prepared receipt image.")
    if type(recognition_json) is not str or not 0 < len(recognition_json) <= _MAX_RECOGNITION_JSON:
        raise ValueError("Invalid recognition result.")
    try:
        result = json.loads(recognition_json, object_pairs_hook=_unique_members,
                            parse_constant=_invalid_constant)
    except (ValueError, RecursionError):
        raise ValueError("Invalid recognition result.") from None
    if type(result) is not dict or result.keys() != {"width", "height", "image_sha256", "payload"}:
        raise ValueError("Invalid recognition result.")
    width, height = unpack_from(">II", png, 16)
    digest = sha256(png).hexdigest()
    if (
        type(result["width"]) is not int or type(result["height"]) is not int
        or (result["width"], result["height"]) != (width, height)
        or result["image_sha256"] != digest or type(result["payload"]) is not dict
    ):
        raise ValueError("Recognition does not match the prepared receipt image.")
    return width, height, digest, result["payload"]


class _Cancellation(Event):
    def __init__(self, cancelled) -> None:
        super().__init__()
        if callable(getattr(cancelled, "call", None)):
            self._poll = cancelled.call
        elif callable(getattr(cancelled, "get", None)):
            self._poll = cancelled.get
        elif callable(cancelled):
            self._poll = cancelled
        else:
            raise TypeError("Invalid receipt cancellation signal.")

    def is_set(self) -> bool:
        return super().is_set() or bool(self._poll())

    def wait(self, timeout: float | None = None) -> bool:
        deadline = None if timeout is None else monotonic() + timeout
        while not self.is_set():
            wait = 0.025 if deadline is None else min(0.025, deadline - monotonic())
            if wait <= 0:
                return False
            super().wait(wait)
        return True


@dataclass(frozen=True, slots=True, repr=False)
class _PreparedReceiptRequest:
    request_id: str
    image_id: str
    encoded_image: bytes
    content_type: str = backend.CONTENT_TYPE
    response_schema: str = backend.REVIEW_SCHEMA


class ReceiptReviewRuntime:
    """Reusable, network-free bridge to the fitted receipt verification pipeline."""

    def __init__(self, profile: bytes, resources: bytes, terminology: bytes | None = None) -> None:
        self._method = None
        self._reconstruction = None
        self._terminology = None
        if terminology is None:
            self._method = _load_application_method(profile, resources)
        else:
            from pipeline.proposed.row_repair_runtime import RowRepairRuntime

            self._reconstruction = RowRepairRuntime.from_bytes(profile, resources)
            self._terminology = load_review_terminology(terminology)

    @classmethod
    def from_base64(cls, profile_b64: str, resources_b64: str,
                    terminology_b64: str | None = None) -> "ReceiptReviewRuntime":
        terminology = None if terminology_b64 is None else _decode_asset(terminology_b64, _MAX_RESOURCE_BYTES)
        return cls(_decode_asset(profile_b64, _MAX_PROFILE_BYTES),
                   _decode_asset(resources_b64, 2 * 1024 * 1024), terminology)

    def process_base64(self, png_b64: str, request_id: str, image_id: str,
                       recognition_json: str, cancelled=None, budget_ms: int = 120_000) -> bytes:
        return self.process_receipt(_decode_asset(png_b64, backend.MAX_IMAGE_BYTES), request_id,
                                    image_id, recognition_json, cancelled, budget_ms)

    def process_receipt(self, png: bytes, request_id: str, image_id: str,
                        recognition_json: str, cancelled=None, budget_ms: int = 120_000) -> bytes:
        if type(budget_ms) is not int or budget_ms <= 0:
            raise backend.LocalImageProcessingRefusal("DEADLINE_EXCEEDED")
        budget = backend.LocalImageProcessingContextV0(
            monotonic() + budget_ms / 1000,
            Event() if cancelled is None else _Cancellation(cancelled),
        )
        backend._checkpoint(budget)
        width, height, digest, payload = _bound_recognition(png, recognition_json)

        def recognize(request, _budget):
            return backend.RetainedLocalImageRecognitionV0(request, digest, width, height, payload)

        runtime = backend.LocalImageRuntimeApprovalV0(recognize, backend.LOCAL_IMAGE_SOURCE_SYSTEM)
        processor = backend.LocalImageReceiptProcessorV0(
            gate_policy=gate.GROCERY_LIVE_GATE_V1, runtime=runtime, proposed_method=self._method,
            reconstruction=self._reconstruction, review_terminology=self._terminology,
        )
        if not _PROCESSING_LOCK.acquire(blocking=False):
            raise backend.LocalImageProcessingRefusal("NATIVE_EXECUTOR_BUSY")
        try:
            if (backend._APPROVED_PROTOTYPE_RUNTIME is not None
                    or gate._APPROVED_GROCERY_POLICY_SHA256 is not None):
                raise backend.LocalImageProcessingRefusal("PROCESSOR_UNAVAILABLE")
            backend._APPROVED_PROTOTYPE_RUNTIME = runtime
            gate._APPROVED_GROCERY_POLICY_SHA256 = gate.GROCERY_LIVE_GATE_V1.policy_sha256
            try:
                return processor(_PreparedReceiptRequest(request_id, image_id, png), budget)
            finally:
                backend._APPROVED_PROTOTYPE_RUNTIME = None
                gate._APPROVED_GROCERY_POLICY_SHA256 = None
        finally:
            _PROCESSING_LOCK.release()

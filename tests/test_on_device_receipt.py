"""Generated token fixtures for the in-process application bridge."""

from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pipeline import backend_local_image_receipt_v0 as backend
from pipeline import gate_c_live_source_gate_v0 as gate
from pipeline.contracts import ReceiptFieldName
from pipeline.on_device_receipt import ReceiptReviewRuntime
from pipeline.proposed.row_repair_runtime import RowRepairResult, RowRepairRuntime, SelectedField
from pipeline.presentation_v1.review_conformance import decode_and_validate_receipt_review_v1
from scripts.serve_receipt_app_v2 import configured_proposed_method
from tests.test_backend_local_image_receipt_v0 import _GENERATED_PNG, _payload


_ROOT = Path(__file__).resolve().parents[1]
_PROFILE = _ROOT / "config/application_proposed_full_pt1_v1.json"
_PRICE_PRIORS = _ROOT / "resources/receipt_pricecatcher_kl_v1.json"


def _recognition(*, payload=None, width=400, digest=None):
    if payload is None:
        payload = _payload("PANTRYPROOF TEST MART", split=True)
        payload["rec_scores"] = [0.91] * len(payload["rec_texts"])
    return json.dumps({"width": width, "height": 200, "payload": payload,
                       "image_sha256": digest or sha256(_GENERATED_PNG).hexdigest()})


@pytest.fixture
def runtime():
    return ReceiptReviewRuntime(_PROFILE.read_bytes(), _PRICE_PRIORS.read_bytes())


def test_fitted_application_configuration_and_bound_ocr_are_used(runtime):
    companion_method = configured_proposed_method()
    assert runtime._method.correction_config == companion_method.correction_config
    assert runtime._method.region == companion_method.region
    assert runtime._method.verification.scorer.sha256 == companion_method.verification.scorer.sha256
    assert runtime._method.verification.calibration.sha256 == companion_method.verification.calibration.sha256
    for role in ReceiptFieldName:
        field = SimpleNamespace(original=SimpleNamespace(field_name=role))
        assert runtime._method.verification.settings_for(field) == companion_method.verification.settings_for(field)

    raw = runtime.process_receipt(_GENERATED_PNG, "req-mobile", "img-mobile", _recognition())
    decode_and_validate_receipt_review_v1(
        raw, expected_request_id="req-mobile", expected_image_id="img-mobile", consumer_mode="LIVE",
        expected_image_width=400, expected_image_height=200,
    )
    output = json.loads(raw)
    assert output["presentation"]["outcome"]["status"] == "RESULT_AVAILABLE"
    assert output["review"]["methodReadiness"] == "POLICY_APPLIED"
    assert len(output["review"]["fields"]) == 7
    first = output["review"]["ocrEvidence"]["tokens"][0]
    assert first["originalText"] == "PANTRYPROOF TEST MART"
    assert first["polygon"] == [[10, 5], [160, 5], [160, 15], [10, 15]]
    assert first["rawConfidence"] == 0.91
    assert backend._APPROVED_PROTOTYPE_RUNTIME is None
    assert gate._APPROVED_GROCERY_POLICY_SHA256 is None


def test_base64_bridge_preserves_insufficient_evidence_outcome():
    def encode(value):
        return b64encode(value).decode("ascii")

    runtime = ReceiptReviewRuntime.from_base64(encode(_PROFILE.read_bytes()), encode(_PRICE_PRIORS.read_bytes()))
    raw = runtime.process_base64(encode(_GENERATED_PNG), "req-empty", "img-empty",
                                 _recognition(payload={"rec_texts": []}))
    output = json.loads(raw)
    assert output["presentation"]["outcome"]["status"] == "SOURCE_EVIDENCE_INSUFFICIENT"
    assert output["review"]["methodReadiness"] == "NOT_EVALUATED"
    assert output["review"]["ocrEvidence"]["tokens"] == []


def test_reconstructed_fields_preserve_original_and_support_missing_fields(monkeypatch):
    def extract(source, *, baseline):
        original = baseline.receipt_output
        item = original.items[0]
        take = lambda field, value, score: SelectedField(
            value, field.source_token_ids, "test-ocr", score, 1, score >= 0.80,
        )
        return RowRepairResult(
            {"store_name": take(original.store_name, original.store_name.value, 0.91),
             "purchase_date": take(original.purchase_date, original.purchase_date.value, 0.92),
             "receipt_total": take(original.receipt_total, original.receipt_total.value, 0.79)},
            ({"description": take(item.description, "MILK", 0.70), "quantity": None,
              "unit_price": take(item.line_total, "5.50", 0.83),
              "line_total": take(item.line_total, item.line_total.value, 0.88)},),
            "test", "STRUCTURED_OUTPUT", "REVIEW_REQUIRED",
        )

    monkeypatch.setattr(RowRepairRuntime, "from_bytes", lambda *_: SimpleNamespace(extract=extract))
    current = ReceiptReviewRuntime(b"test model", b"test resources", _PRICE_PRIORS.read_bytes())
    raw = current.process_receipt(_GENERATED_PNG, "req-reconstructed", "img-reconstructed", _recognition())
    output = json.loads(raw)
    assert output["presentation"]["outcome"]["status"] == "RESULT_AVAILABLE"
    assert output["review"]["methodVersion"] == "pantryproof-proposed-v2-retailer-row-repair-v1"
    assert output["review"]["receiptDisposition"] == "REVIEW_REQUIRED"
    fields = {field["role"]: field for field in output["review"]["fields"]}
    quantity = fields["QUANTITY"]
    assert quantity["originalB2"]["value"] == "2"
    assert quantity["selectedPreReview"]["status"] == "MISSING"
    assert quantity["fieldDisposition"] == "REVIEW_REQUIRED"
    assert fields["UNIT_PRICE"]["calibratedProbability"] == 0.83
    assert fields["UNIT_PRICE"]["fieldDisposition"] == "AUTO_ACCEPTED"


@pytest.mark.parametrize("change", ("profile", "prices"))
def test_asset_identity_is_required(change):
    profile, resources = _PROFILE.read_bytes(), _PRICE_PRIORS.read_bytes()
    if change == "profile":
        profile += b" "
    else:
        resources += b" "
    with pytest.raises(ValueError, match="identity refused"):
        ReceiptReviewRuntime(profile, resources)


@pytest.mark.parametrize("recognition", (_recognition(width=399), _recognition(digest="0" * 64)))
def test_recognition_from_another_image_is_refused(runtime, recognition):
    with pytest.raises(ValueError, match="does not match"):
        runtime.process_receipt(_GENERATED_PNG, "req-wrong", "img-wrong", recognition)


def test_java_style_cancellation_releases_runtime_approval(runtime):
    calls = 0

    def cancel_in_processor():
        nonlocal calls
        calls += 1
        return calls == 2

    with pytest.raises(backend.LocalImageProcessingRefusal, match="CANCELLED"):
        runtime.process_receipt(_GENERATED_PNG, "req-cancel", "img-cancel", _recognition(),
                                cancelled=SimpleNamespace(call=cancel_in_processor))
    assert backend._APPROVED_PROTOTYPE_RUNTIME is None
    assert gate._APPROVED_GROCERY_POLICY_SHA256 is None
    result = runtime.process_receipt(_GENERATED_PNG, "req-retry", "img-retry", _recognition())
    assert json.loads(result)["review"]["methodReadiness"] == "POLICY_APPLIED"

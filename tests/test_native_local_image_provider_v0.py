"""Source-only T12 test definitions with generated inputs and non-native executors."""

from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from threading import Event
from time import monotonic

from PIL import Image
from PIL.PngImagePlugin import PngInfo
import pytest

from pipeline import backend_local_image_receipt_v0 as t10
from pipeline import real_receipt_http_service_v1 as t09
from pipeline.native_local_image_provider_v0 import (
    NativeLocalImageCompletionV0,
    NativeLocalImageProviderV0,
    NativeLocalImageStatusV0,
    ProfiledLocalImageOcrRequest,
    RasterPreparationProfile,
    _prepare_frame,
)
from pipeline.presentation_v1.local_image_projection_v0 import LocalImagePresentationContextV0


def _png(size=(2, 1)) -> bytes:
    metadata = PngInfo()
    metadata.add_text("Comment", "generated metadata for the admission test")
    with BytesIO() as stream, Image.new("RGBA", size, (33, 55, 77, 0)) as image:
        image.putpixel((0, 0), (10, 20, 30, 255))
        image.save(stream, format="PNG", pnginfo=metadata)
        return stream.getvalue()


def _request(encoded=None) -> t10.LocalImageOcrRequestV0:
    if encoded is None:
        encoded = _png()
    presentation = LocalImagePresentationContextV0("req-t12", "img-t12", "rct-t12", "alias-t12")
    return t10.LocalImageOcrRequestV0(
        presentation, "image/png", encoded, sha256(encoded).hexdigest(), "gat-t12"
    )


def _context() -> t10.LocalImageProcessingContextV0:
    return t10.LocalImageProcessingContextV0(monotonic() + 60, Event())


def _complete(frame, payload) -> NativeLocalImageCompletionV0:
    return NativeLocalImageCompletionV0(
        frame.binding, NativeLocalImageStatusV0.COMPLETED,
        native_stopped=True, cleanup_confirmed=True, payload=payload,
    )


def _unexpected_executor(frame, context):
    pytest.fail("This request must be refused before calling the executor.")


def _refuses(code, provider, request, context):
    with pytest.raises(t10.LocalImageProcessingRefusal) as failure:
        provider(request, context)
    assert failure.value.code == code


def test_default_provider_is_unavailable():
    _refuses("PROCESSOR_UNAVAILABLE", NativeLocalImageProviderV0(), _request(), _context())


def test_t10_and_t09_bridge_stay_unavailable_without_operational_pins():
    request = _request()
    admitted = t09.ReceiptRequest(
        request.presentation.request_id, request.presentation.image_id,
        request.content_type, request.encoded_image,
    )
    processor = t10.as_t09_receipt_processor_v0(t10.LocalImageReceiptProcessorV0())
    assert processor(admitted, t09.ProcessingContext(monotonic() + 60)) is t09.ProcessingRefusal.UNAVAILABLE


def test_exact_png_and_raster_binding_through_the_t10_recognition_seam():
    request = _request()
    context = _context()
    original_png = request.encoded_image
    expected_pixels = bytes((30, 20, 10, 255, 255, 255))
    evidence = {
        "rec_texts": ["  ORIGINAL  "],
        "rec_scores": [0.82],
        "rec_polys": [[[0, 0], [2, 0], [2, 1], [0, 1]]],
    }
    calls = []

    def executor(frame, budget):
        calls.append(frame.binding)
        binding = frame.binding
        assert (binding.request_id, binding.image_id) == ("req-t12", "img-t12")
        assert binding.attempt_id == request.gate_result_id
        assert type(frame.packed_bgr8) is bytes and frame.packed_bgr8 == expected_pixels
        assert (binding.width, binding.height) == (2, 1)
        assert binding.encoded_sha256 == sha256(original_png).hexdigest()
        assert binding.bgr8_sha256 == sha256(expected_pixels).hexdigest()
        assert budget.deadline == context.deadline and budget.cancel_event is context.cancel_event
        return _complete(frame, evidence)

    provider: t10.LocalImageOcrProviderV0 = NativeLocalImageProviderV0(executor)
    retained = t10._recognize(provider, request, context)
    evidence["rec_texts"][0] = "changed after completion"
    evidence["rec_polys"][0][0][0] = 1

    assert len(calls) == 1
    assert type(retained) is t10.RetainedLocalImageRecognitionV0 and retained.request is request
    assert retained.request.encoded_image is original_png
    assert retained.image_sha256 == sha256(original_png).hexdigest()
    assert (retained.width, retained.height) == (2, 1)
    assert t10._snapshot_payload(retained) == {
        "rec_texts": ("  ORIGINAL  ",),
        "rec_scores": (0.82,),
        "rec_polys": (((0, 0), (2, 0), (2, 1), (0, 1)),),
    }


def test_input_digest_mismatch_is_refused_before_dispatch():
    request = replace(_request(), image_sha256="0" * 64)
    _refuses(
        "OCR_SOURCE_BINDING_MISMATCH", NativeLocalImageProviderV0(_unexpected_executor),
        request, _context(),
    )


@pytest.mark.parametrize("invalid", ("media", "encoded-size", "dimensions", "malformed"))
def test_invalid_image_is_refused_before_dispatch(invalid):
    if invalid == "media":
        request = replace(_request(), content_type="image/jpeg")
    elif invalid == "encoded-size":
        request = _request(b"x" * (t09.MAX_IMAGE_BYTES + 1))
    elif invalid == "dimensions":
        request = _request(_png((t09.MAX_IMAGE_DIMENSION + 1, 1)))
    else:
        request = _request(b"malformed PNG")
    code = (
        "INVALID_ADMITTED_REQUEST" if invalid in ("media", "encoded-size") else "INVALID_ADMITTED_IMAGE"
    )
    _refuses(code, NativeLocalImageProviderV0(_unexpected_executor), request, _context())


@pytest.mark.parametrize(
    ("field", "wrong"),
    (
        ("attempt_id", "old-attempt"), ("request_id", "other-request"), ("image_id", "other-image"),
        ("encoded_sha256", "0" * 64), ("bgr8_sha256", "0" * 64), ("width", 1), ("height", True),
    ),
)
def test_executor_binding_mismatch_is_refused(field, wrong):
    def executor(frame, context):
        completion = _complete(frame, {"rec_texts": []})
        return replace(completion, binding=replace(completion.binding, **{field: wrong}))

    _refuses(
        "OCR_SOURCE_BINDING_MISMATCH", NativeLocalImageProviderV0(executor), _request(), _context()
    )


def test_mutated_executor_input_cannot_replace_the_independent_binding():
    def executor(frame, context):
        object.__setattr__(frame.binding, "image_id", "different-image")
        return _complete(frame, {"rec_texts": []})

    _refuses(
        "OCR_SOURCE_BINDING_MISMATCH", NativeLocalImageProviderV0(executor), _request(), _context()
    )


@pytest.mark.parametrize(
    "payload",
    (
        {"rec_texts": ["x" * 257]},
        {"rec_texts": ["WORD"], "rec_scores": [float("nan")]},
        {"rec_texts": ["WORD"], "rec_boxes": [[0, 0, 3, 1]]},
        {"rec_texts": ["WORD"], "rec_scores": []},
    ),
    ids=("text-bound", "score-bound", "frame-bound", "parallel-arrays"),
)
def test_invalid_recognition_is_refused(payload):
    provider = NativeLocalImageProviderV0(lambda frame, context: _complete(frame, payload))
    _refuses("INVALID_RECOGNITION", provider, _request(), _context())


def test_zero_token_completion_is_distinct_from_execution_failure():
    def failure(frame, context):
        return NativeLocalImageCompletionV0(
            frame.binding, NativeLocalImageStatusV0.FAILED,
            native_stopped=True, cleanup_confirmed=True,
        )

    provider = NativeLocalImageProviderV0(lambda frame, context: _complete(frame, {"rec_texts": []}))
    request = _request()
    assert provider(request, _context()).payload == {"rec_texts": ()}
    _refuses("OCR_ENGINE_FAILURE", NativeLocalImageProviderV0(failure), request, _context())


@pytest.mark.parametrize("interruption", ("deadline", "cancellation"))
def test_interruption_refuses_before_dispatch(interruption):
    context = _context()
    if interruption == "deadline":
        context = replace(context, deadline=monotonic() - 1)
    else:
        context.cancel_event.set()
    code = "DEADLINE_EXCEEDED" if interruption == "deadline" else "CANCELLED"
    _refuses(code, NativeLocalImageProviderV0(_unexpected_executor), _request(), context)


@pytest.mark.parametrize("interruption", ("deadline", "cancellation"))
def test_interruption_after_dispatch_suppresses_clean_late_recognition(monkeypatch, interruption):
    now = [monotonic()]
    context = t10.LocalImageProcessingContextV0(now[0] + 60, Event())
    monkeypatch.setattr(t10, "monotonic", lambda: now[0])

    def executor(frame, budget):
        if interruption == "deadline":
            now[0] = budget.deadline
        else:
            budget.cancel_event.set()
        return _complete(frame, {"rec_texts": ["LATE"]})

    code = "DEADLINE_EXCEEDED" if interruption == "deadline" else "CANCELLED"
    _refuses(code, NativeLocalImageProviderV0(executor), _request(), context)


@pytest.mark.parametrize("missing", ("native_stopped", "cleanup_confirmed"))
def test_unconfirmed_native_teardown_suppresses_recognition_and_closes_admission(missing):
    calls = []

    def executor(frame, context):
        calls.append(frame.binding)
        return replace(_complete(frame, {"rec_texts": ["DISCARDED"]}), **{missing: False})

    provider = NativeLocalImageProviderV0(executor)
    _refuses("NATIVE_TEARDOWN_UNCONFIRMED", provider, _request(), _context())
    _refuses("PROCESSOR_UNAVAILABLE", provider, _request(), _context())
    assert len(calls) == 1


def test_executor_exception_proves_neither_termination_nor_cleanup():
    def executor(frame, context):
        raise RuntimeError("generated private diagnostic")

    provider = NativeLocalImageProviderV0(executor)
    _refuses("NATIVE_TEARDOWN_UNCONFIRMED", provider, _request(), _context())
    _refuses("PROCESSOR_UNAVAILABLE", provider, _request(), _context())


def _profiled(request, profile=RasterPreparationProfile.MEDIAN_STRETCH_BGR8_V1):
    return ProfiledLocalImageOcrRequest(request.presentation, request.content_type, request.encoded_image,
                                        request.image_sha256, request.gate_result_id, profile)


def _encoded(image):
    with BytesIO() as stream:
        image.save(stream, format="PNG")
        return stream.getvalue()


def test_legacy_profile_byte_oracle_and_explicit_selection():
    with Image.new("RGBA", (3, 1)) as image:
        image.putdata([(10, 20, 30, 255), (3, 5, 7, 0), (10, 90, 170, 128)])
        request = _request(_encoded(image))
    expected = bytes((30, 20, 10, 255, 255, 255, 212, 172, 132))
    for selected in (request, _profiled(request, RasterPreparationProfile.WHITE_BGR8_V0)):
        frame, encoded, presentation = _prepare_frame(selected, _context())
        assert presentation is request.presentation and encoded is request.encoded_image
        assert frame.preparation_profile.value == "white-bgr8-v0"
        assert frame.packed_bgr8 == expected
        assert frame.binding.bgr8_sha256 == sha256(expected).hexdigest()


@pytest.mark.parametrize("invalid", [None, "unapproved", 1])
def test_unsupported_profile_refused_before_decode(monkeypatch, invalid):
    from pipeline import native_local_image_provider_v0 as module

    monkeypatch.setattr(module, "_png_for_decoding", lambda *_: pytest.fail("unexpected decoding"))
    _refuses("INVALID_ADMITTED_REQUEST", NativeLocalImageProviderV0(_unexpected_executor),
             _profiled(_request(), invalid), _context())


@pytest.mark.parametrize("background,impulse", [(50, 255), (200, 0)])
def test_median_removes_isolated_noise_before_stretch(background, impulse):
    with Image.new("L", (9, 9), background) as image:
        image.putpixel((4, 4), impulse)
        request = _request(_encoded(image))
    legacy = _prepare_frame(request, _context())[0]
    assert legacy.packed_bgr8[120:123] == bytes([impulse]) * 3
    enhanced = _prepare_frame(_profiled(request), _context())[0]
    assert enhanced.packed_bgr8 == bytes([background]) * (9 * 9 * 3)
    assert enhanced.binding.bgr8_sha256 != legacy.binding.bgr8_sha256


@pytest.mark.parametrize("size,level", [((1, 1), 0), ((1, 7), 255), ((7, 1), 114),
                                       ((t09.MAX_IMAGE_DIMENSION, t09.MAX_IMAGE_DIMENSION), 71)])
def test_flat_rasters_keep_levels_and_dimensions(size, level):
    with Image.new("L", size, level) as image:
        frame = _prepare_frame(_profiled(_request(_encoded(image))), _context())[0]
    assert (frame.binding.width, frame.binding.height) == size
    assert frame.packed_bgr8 == bytes([level]) * (3 * size[0] * size[1])


def test_replicated_border_median_on_two_by_two_image():
    with Image.new("L", (2, 2)) as image:
        image.putdata([10, 20, 30, 40])
        frame = _prepare_frame(_profiled(_request(_encoded(image))), _context())[0]
    # Clamping gives medians [20, 20, 30, 30] before the global stretch.
    assert frame.packed_bgr8 == bytes([0] * 6 + [255] * 6)


def test_palette_transparency_is_composited_before_enhancement():
    with Image.new("P", (9, 3)) as image:
        image.putpalette([0, 0, 0, 80, 80, 80, 170, 170, 170] + [0] * (768 - 9))
        image.info["transparency"] = bytes([0, 128, 255])
        image.putdata(([0] * 3 + [1] * 3 + [2] * 3) * 3)
        frame = _prepare_frame(_profiled(_request(_encoded(image))), _context())[0]
    # Effective grays are 255, 167 and 170. Stretch [167,255] with nearest rounding.
    assert frame.packed_bgr8 == (bytes([255] * 9 + [0] * 9 + [9] * 9)) * 3


@pytest.mark.parametrize("profile", tuple(RasterPreparationProfile))
def test_both_providers_receive_the_same_bound_raster(tmp_path, monkeypatch, profile):
    from pipeline.subprocess_ocr_provider import SubprocessOcrProvider

    # Generated acquisition precedes the crop. Only the submitted crop crosses the provider boundary.
    with Image.new("RGB", (11, 9), (19, 40, 18)) as original:
        for y in range(7):
            for x in range(9):
                original.putpixel((x + 1, y + 1), (100 + x // 3, 140 + min(y // 2, 2), 37))
        acquired = _encoded(original)
        with original.crop((1, 1, 10, 8)) as cropped:
            submitted = _encoded(cropped)
    acquired_sha = sha256(acquired).hexdigest()
    request = _profiled(_request(submitted), profile)
    captured = []
    payload = {"rec_texts": ["GENERATED"], "rec_boxes": [[2, 1, 5, 3]]}

    def native(frame, context):
        captured.append(frame)
        return _complete(frame, payload)

    def conventional(frame, context, scratch):
        captured.append(frame)
        return {"bgr8_sha256": sha256(frame.packed_bgr8).hexdigest(), "payload": payload}

    subprocess_provider = SubprocessOcrProvider("unused", "unused", "unused", scratch_dir=tmp_path)
    monkeypatch.setattr(subprocess_provider, "_run", conventional)
    for provider in (NativeLocalImageProviderV0(native), subprocess_provider):
        retained = provider(request, _context())
        assert retained.request is request and retained.image_sha256 == sha256(submitted).hexdigest()
        assert retained.payload["rec_boxes"] == ((2, 1, 5, 3),)
    expected = bytearray()
    for y in range(7):
        for x in range(9):
            if profile is RasterPreparationProfile.WHITE_BGR8_V0:
                expected.extend((37, 140 + min(y // 2, 2), 100 + x // 3))
            else:
                levels = (0, 128, 255)
                expected.extend((37, levels[min(y // 2, 2)], levels[x // 3]))
    native_frame, conventional_frame = captured
    assert native_frame == conventional_frame == _prepare_frame(request, _context())[0]
    for frame in captured:
        assert frame.preparation_profile is profile and type(frame.packed_bgr8) is bytes
        assert frame.packed_bgr8 == expected
        binding = frame.binding
        assert (binding.width, binding.height) == (9, 7)
        assert (binding.request_id, binding.image_id, binding.attempt_id) == ("req-t12", "img-t12", "gat-t12")
        assert binding.encoded_sha256 == request.image_sha256 == sha256(submitted).hexdigest()
        assert binding.bgr8_sha256 == sha256(expected).hexdigest()
        assert len({acquired_sha, binding.encoded_sha256, binding.bgr8_sha256}) == 3


@pytest.mark.parametrize("interruption", ["cancel", "deadline"])
def test_interruption_during_enhancement_prevents_ocr(monkeypatch, interruption):
    budget = _context()
    now = [monotonic()]
    monkeypatch.setattr(t10, "monotonic", lambda: now[0])
    median = Image.Image.filter

    def interrupt(image, filter):
        filtered = median(image, filter)
        if interruption == "cancel":
            budget.cancel_event.set()
        else:
            now[0] = budget.deadline
        return filtered

    monkeypatch.setattr(Image.Image, "filter", interrupt)
    code = "CANCELLED" if interruption == "cancel" else "DEADLINE_EXCEEDED"
    _refuses(code, NativeLocalImageProviderV0(_unexpected_executor), _profiled(_request()), budget)


def test_enhanced_profile_enforces_existing_admission_bounds():
    provider = NativeLocalImageProviderV0(_unexpected_executor)
    _refuses("INVALID_ADMITTED_IMAGE", provider,
             _profiled(_request(_png((t09.MAX_IMAGE_DIMENSION + 1, 1)))), _context())
    _refuses("INVALID_ADMITTED_REQUEST", provider,
             _profiled(_request(b"x" * (t09.MAX_IMAGE_BYTES + 1))), _context())

"""One development-only inference on the pinned L05 generated receipt.

After separate runtime and custody approval, use the pinned interpreter with
`-B -m scripts.dev_generated_ocr_demo_v0 --execute`. Supply the approved JSON
profile on stdin. The profile has four members: base_interpreter, model_root,
recognizer, scratch_root. A file pin is [byte_length, lowercase_sha256].
The recognizer object maps the three inference filenames to file pins.

The launcher must enforce the approved process deadline and memory ceiling,
establish offline operation and confirm exit and scratch cleanup. This
module supplies application-level guards and prints a technical summary with
the allowlisted B2 field values when validation and runner cleanup succeed.
"""

from __future__ import annotations

from collections import Counter
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import re
from secrets import token_hex
import stat
import sys
import tempfile
from time import monotonic_ns

from pipeline.backend_generated_paddleocr_v0 import (
    GeneratedPaddleOcrRefusalV0,
    process_generated_paddleocr_result_v0,
)
from pipeline.backend_synthetic_coordinator_v0 import (
    SyntheticCoordinatorRejectionReasonV0 as Rejection,
    SyntheticCoordinatorRejectionV0,
)
from pipeline.contracts import FieldStatus, ReceiptExtractionStatus, SourceProvenance
from pipeline.gate_c_local_ocr_v0 import _decode_png
from pipeline.presentation_v1.conformance import decode_and_validate_presentation_v1
from pipeline.presentation_v1.synthetic_failure_projection_v0 import SyntheticFailureContextV0
from scripts import gate_c_ocr_b2_probe_v0 as probe
from scripts import synthetic_receipt_backend_smoke_v0 as l05


_ROOT = Path(__file__).resolve().parents[1]
_IMAGE = _ROOT / "data" / "working" / "ocr_smoke" / "synthetic_receipt.png"
_IMAGE_PIN = (27969, "4bb6cdd2b0bbc7e0652d622ed0a5959c2fca05155444358af5ec8596f376578e")
_PIXEL_PIN = "4cdf6c56f44a79e5dadcda03ee5bc51238621f83c4236737aa1847e846f2d1d9"
_LAUNCHER = _ROOT / ".venv" / "Scripts" / "python.exe"
_LAUNCHER_PIN = (255320, "200d001707ed494066ef00e31e38330e32490c2a74a450ca5d66d2179396fd0e")
_CONFIG = _ROOT / ".venv" / "Lib" / "site-packages" / "paddlex" / "configs" / "pipelines" / "OCR.yaml"
_CONFIG_PIN = (1037, "32b833e0484237a62d1b400e717179eaa2e8c26b2148d10aadaa25450721f431")
_DETECTOR_PINS = {
    "inference.json": (312150, "0f1a7ec35da36173529c7a60238b7f7919e3831929c3f700ad90ad4896adecd5"),
    "inference.pdiparams": (61960476, "85218d2e3d98f5a21c58b4220627be923a97aee5db3cc71f39536ab31ac53960"),
    "inference.yml": (886, "7298d5ead546584af2504d03355f881ac7a7bc0eb1e282d3e159277c1d0af871"),
}
_EXTRA_VERSIONS = {"numpy": "2.3.5", "opencv-contrib-python": "4.10.0.84", "PyYAML": "6.0.2"}
_SHA256 = re.compile(r"[0-9a-f]{64}")
_MODEL_FILE_LIMITS = {"inference.json": 16 << 20, "inference.pdiparams": 512 << 20, "inference.yml": 1 << 20}
_TIME_NS = 180_000_000_000
_REJECTION_STAGE = {
    Rejection.INVALID_INPUT: "OCR_ADAPTER",
    Rejection.INVALID_GATE_RESULT: "GATE_C",
    Rejection.GATE_EXCEPTION: "GATE_C",
    Rejection.ATTACHMENT_REJECTED: "GATE_ATTACHMENT",
    Rejection.B2_EXCEPTION: "B2",
    Rejection.INVALID_B2_RESULT: "B2",
    Rejection.PROJECTION_REJECTED: "V1_PROJECTION",
}


def _mapping(entries):
    result = dict(entries)
    if len(result) != len(entries):
        raise ValueError("Duplicate profile key.")
    return result


def _pin(value, maximum):
    if not (type(value) is list and len(value) == 2
            and type(value[0]) is int and 0 < value[0] <= maximum
            and type(value[1]) is str and _SHA256.fullmatch(value[1])):
        raise ValueError("Invalid file pin.")
    return tuple(value)


def _local_path(value):
    if type(value) is not str or "\0" in value:
        raise ValueError("Invalid local path.")
    path = Path(value)
    if not path.is_absolute() or path.drive.startswith("\\\\") or ".." in path.parts:
        raise ValueError("Invalid local path.")
    for part in (path, *path.parents):
        if part.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Reparse points are outside the profile.")
    return path


def _read_profile():
    data = sys.stdin.buffer.read(8193)
    if len(data) > 8192:
        raise ValueError("Profile byte limit exceeded.")
    profile = json.loads(data.decode("utf-8"), object_pairs_hook=_mapping)
    if type(profile) is not dict or set(profile) != {
        "base_interpreter", "model_root", "recognizer", "scratch_root",
    }:
        raise ValueError("Invalid profile shape.")
    rec = profile["recognizer"]
    if type(rec) is not dict or set(rec) != set(_MODEL_FILE_LIMITS):
        raise ValueError("Incomplete recognizer pins.")
    return (
        _pin(profile["base_interpreter"], 32 << 20),
        _local_path(profile["model_root"]),
        {name: _pin(rec[name], limit) for name, limit in _MODEL_FILE_LIMITS.items()},
        _local_path(profile["scratch_root"]),
    )


def _check_file_size(path, length):
    _local_path(str(path))
    if not path.is_file() or path.stat().st_size != length:
        raise ValueError("Pinned file length differs.")


def _check_file(path, pin):
    _check_file_size(path, pin[0])
    if l05._digest(path) != pin[1]:
        raise ValueError("Pinned file identity mismatch.")


def _check_deadline(deadline):
    if monotonic_ns() >= deadline:
        raise TimeoutError("Development deadline reached.")


def _open_engine(directories):
    from paddleocr import PaddleOCR
    from paddlex.inference.pipelines.ocr.result import OCRResult

    return PaddleOCR(
        paddlex_config=str(_CONFIG),
        text_detection_model_name=l05._MODEL_NAMES[0], text_detection_model_dir=str(directories[0]),
        text_recognition_model_name=l05._MODEL_NAMES[1], text_recognition_model_dir=str(directories[1]),
        device="cpu", cpu_threads=2, enable_mkldnn=False, use_doc_orientation_classify=False,
        use_doc_unwarping=False, use_textline_orientation=False, return_word_box=False,
    ), OCRResult


def _extraction_summary(output):
    fields = [output.store_name, output.purchase_date, output.receipt_total]
    fields.extend(field for row in output.items for field in row.fields)
    extracted = Counter(field.field_name.value for field in fields if field.status is FieldStatus.EXTRACTED)
    return {"extraction_status": output.extraction_status.value, "item_rows": len(output.items),
            "extracted_fields": dict(extracted)}


def _extraction_values(output):
    def entry(field):
        return {
            "status": field.status.value,
            "value": field.value if field.status is FieldStatus.EXTRACTED else None,
        }

    return {
        "store_name": entry(output.store_name),
        "purchase_date": entry(output.purchase_date),
        "receipt_total": entry(output.receipt_total),
        "items": [
            {
                "item_description": entry(row.description),
                "quantity": entry(row.quantity),
                "unit_price": entry(row.unit_price),
                "line_total": entry(row.line_total),
            }
            for row in output.items
        ],
    }


def _compose(recognized, digest, summary):
    ticket = probe.Ticket(*(prefix + token_hex(16) for prefix in ("req-", "img-", "rct-", "att-")))
    context = SyntheticFailureContextV0(ticket.request_id, ticket.image_id, ticket.attempt_id[4:], "FIXTURE")
    provenance = SourceProvenance("DEV_GENERATED_PADDLEOCR_V0", ticket.image_id, digest)
    gate_id = "gat-" + token_hex(16)
    source = None

    def validate_source(adapted):
        nonlocal source
        probe._verify_adapted_source(adapted, recognized, ticket, provenance)
        source = adapted
        summary["ocr_adapter"] = "PASS"

    result = process_generated_paddleocr_result_v0(
        result=recognized, receipt_id=ticket.receipt_id, result_request_id=ticket.request_id,
        result_image_id=ticket.image_id, provenance=provenance, gate_result_id=gate_id,
        context=context, validate_source=validate_source, producer_id="DEV_GENERATED_PADDLEOCR_V0",
    )
    if type(result) is GeneratedPaddleOcrRefusalV0:
        summary["first_failure"] = "OCR_ADAPTER" if source is None else "HANDOFF"
        return
    gate = result.trace.gate_result
    b2 = result.trace.b2_result
    output = None
    if gate is not None:
        summary["gate_c"] = gate.decision.value
    if type(result.result) is SyntheticCoordinatorRejectionV0:
        summary["first_failure"] = _REJECTION_STAGE.get(result.result.reason, "COORDINATOR")
        if summary["first_failure"] == "B2":
            summary["b2"] = "FAIL"
        elif summary["first_failure"] == "V1_PROJECTION":
            summary["dynamic_v1"] = "FAIL"
    if b2 is not None:
        probe._verify_trace(result, source)
        output = b2.receipt_output
        if output is None:
            summary["b2"] = "INSUFFICIENT_FALLBACK"
        elif summary["b2"] != "FAIL":
            summary["b2"] = "FAIL" if output.extraction_status is ReceiptExtractionStatus.FAILED else "PASS"
            summary.update(_extraction_summary(output))
    if type(result.result) is not bytes:
        summary["first_failure"] = summary["first_failure"] or "V1_PROJECTION"
        return
    summary["first_failure"] = "V1_VALIDATION"
    summary["dynamic_v1"] = "FAIL"
    dto = decode_and_validate_presentation_v1(
        result.result, expected_request_id=context.request_id, expected_image_id=context.image_id,
        consumer_mode="FIXTURE",
    )
    first_failure = {"FAIL": "B2", "INSUFFICIENT_FALLBACK": "GATE_C_INSUFFICIENT"}.get(summary["b2"])
    summary.update(dynamic_v1="PASS", v1_outcome=dto.outcome.status, first_failure=first_failure)
    if (first_failure is None and summary["b2"] == "PASS"
            and dto.outcome.status == "RESULT_AVAILABLE" and output is not None):
        summary["first_failure"] = "EXTRACTION_EVIDENCE"
        values = _extraction_values(output)
        summary["first_failure"] = None
        return values


def _run():
    summary = {
        "profile": "DEVELOPMENT_ONLY", "inference_attempts": 0, "native_record": False,
        "ocr_adapter": "NOT_RUN", "gate_c": "NOT_RUN", "b2": "NOT_RUN", "dynamic_v1": "NOT_RUN",
        "first_failure": None, "engine_cleanup": "NOT_CREATED", "scratch_cleanup": "NOT_CREATED",
    }
    deadline = monotonic_ns() + _TIME_NS
    stage, scratch = "RUNTIME_PREFLIGHT", None
    pending_values = None
    l05._guard_failure = None
    try:
        if sys.platform != "win32" or not sys.dont_write_bytecode or Path(sys.executable) != _LAUNCHER:
            raise ValueError("Wrong development interpreter.")
        base_pin, model_root, rec_pins, scratch_parent = _read_profile()
        l05._runtime()
        if {name: version(name) for name in _EXTRA_VERSIONS} != _EXTRA_VERSIONS:
            raise ValueError("Additional runtime pins differ.")
        _check_file(_LAUNCHER, _LAUNCHER_PIN)
        _check_file(Path(sys._base_executable), base_pin)
        _check_file(_CONFIG, _CONFIG_PIN)
        stage = "MODEL_PREFLIGHT"
        model_dirs = tuple(model_root / name for name in l05._MODEL_NAMES)
        model_pins = (_DETECTOR_PINS, rec_pins)
        for directory, pins in zip(model_dirs, model_pins, strict=True):
            for name, pin in pins.items():
                _check_deadline(deadline)
                _check_file_size(directory / name, pin[0])
        stage = "INPUT_PIN"
        _local_path(str(_IMAGE))
        with _IMAGE.open("rb") as stream:
            encoded = stream.read(_IMAGE_PIN[0] + 1)
        if (len(encoded), sha256(encoded).hexdigest()) != _IMAGE_PIN:
            raise ValueError("Generated image pin differs.")
        backing, rgb, bgr = _decode_png(encoded)
        if rgb != _PIXEL_PIN or bgr != _PIXEL_PIN:
            raise ValueError("Generated pixel pins differ.")
        summary["input_sha256"] = _IMAGE_PIN[1]
        summary["input_bgr_sha256"] = bgr
        stage = "SCRATCH_PREFLIGHT"
        if (not scratch_parent.is_dir() or scratch_parent.is_relative_to(_ROOT)
                or scratch_parent.is_relative_to(model_root)
                or model_root.is_relative_to(scratch_parent)):
            raise ValueError("Scratch must be outside the project and model tree.")
        _check_deadline(deadline)
        with tempfile.TemporaryDirectory(prefix="pantryproof-t11-", dir=scratch_parent) as temporary:
            scratch = Path(temporary)
            with l05._offline_scope(scratch), l05._quiet():
                engine = iterator = official_models = restore_resolver = None
                try:
                    stage = "MODEL_PREFLIGHT"
                    observed, model_dirs = l05._model_preflight(model_dirs)
                    for record, pins in zip(observed, model_pins, strict=True):
                        if {row["file"]: (row["bytes"], row["sha256"]) for row in record["files"]} != pins:
                            raise ValueError("Pinned model identity differs.")
                    _check_deadline(deadline)
                    stage = "ENGINE_INITIALIZATION"
                    with l05._optional_ccache_probe() as _probes:
                        import numpy as np
                        from paddlex.inference.utils.official_models import official_models

                        restore_resolver = official_models.get_model_path
                        official_models.get_model_path = l05._deny
                        engine, record_type = _open_engine(model_dirs)
                    summary["engine_cleanup"] = "PENDING"
                    array = np.ndarray((700, 1100, 3), dtype=np.uint8, buffer=backing)
                    stage = "IMAGE_ASSOCIATION"
                    if not probe._array_ok(array, backing, bgr, np):
                        raise ValueError("Image array identity differs.")
                    _check_deadline(deadline)
                    stage = "NATIVE_INFERENCE"
                    summary["inference_attempts"] = 1
                    iterator, original, refusal = probe._record(engine, array, record_type)
                    if refusal is not None:
                        summary["native_refusal"] = refusal.value
                        raise ValueError("Native record unavailable.")
                    summary["native_record"] = True
                    stage = "IMAGE_ASSOCIATION"
                    probe._association(original, array)
                    if not probe._array_ok(array, backing, bgr, np):
                        raise ValueError("Image changed during inference.")
                    summary["image_association"] = "PASS"
                    stage = "RECOGNITION_ADMISSION"
                    recognized = probe._recognition(original, np)
                    summary["recognized_regions"] = len(recognized["rec_texts"])
                    stage = "T03_HANDOFF"
                    _check_deadline(deadline)
                    pending_values = _compose(recognized, _IMAGE_PIN[1], summary)
                finally:
                    for resource in (iterator, engine):
                        if resource is not None:
                            try:
                                resource.close()
                            except (Exception, KeyboardInterrupt):
                                summary["engine_cleanup"] = "FAIL"
                    if summary["engine_cleanup"] == "PENDING":
                        summary["engine_cleanup"] = "PASS"
                    if restore_resolver is not None:
                        official_models.get_model_path = restore_resolver
        stage = "DEADLINE"
        _check_deadline(deadline)
    except (Exception, KeyboardInterrupt):
        summary["first_failure"] = summary["first_failure"] or stage
    if scratch is not None:
        try:
            scratch.lstat()
        except FileNotFoundError:
            summary["scratch_cleanup"] = "PASS"
        except OSError:
            summary["scratch_cleanup"] = "UNCONFIRMED"
        else:
            summary["scratch_cleanup"] = "FAIL"
    if l05._guard_failure is not None:
        summary["guard"] = "VIOLATION"
        summary["first_failure"] = summary["first_failure"] or "OFFLINE_GUARD"
    if summary["engine_cleanup"] == "FAIL" or summary["scratch_cleanup"] in ("FAIL", "UNCONFIRMED"):
        summary["first_failure"] = summary["first_failure"] or "CLEANUP"
    if pending_values is not None and summary["first_failure"] is None:
        if summary["engine_cleanup"] != "PASS" or summary["scratch_cleanup"] != "PASS":
            summary["first_failure"] = "CLEANUP"
        elif monotonic_ns() >= deadline:
            summary["first_failure"] = "DEADLINE"
        else:
            summary["extracted_values"] = pending_values
    return summary


def main():
    if sys.argv[1:] != ["--execute"]:
        print(json.dumps({"first_failure": "EXECUTION_PROFILE_REQUIRED", "inference_attempts": 0}))
        return 2
    summary = _run()
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary["first_failure"] is None and summary["b2"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())

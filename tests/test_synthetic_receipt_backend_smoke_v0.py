"""Mocked-engine unit/integration tests; these do NOT establish real OCR.

Actual offline model inference is the separate ``python -B -m scripts.
synthetic_receipt_backend_smoke_v0`` execution. Shared Contract V0, adapter,
S02, B2 and V1 implementation execute genuinely in successful tests here.
"""

from contextlib import contextmanager, nullcontext
from dataclasses import asdict
from hashlib import sha256
import importlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from scripts import synthetic_receipt_backend_smoke_v0 as smoke
from pipeline import backend_synthetic_coordinator_v0 as s02
from pipeline import layout_b2, ocr_adapter
from pipeline.presentation_v1 import b2_synthetic_projection_v0 as s01
from pipeline.presentation_v1.conformance import decode_and_validate_presentation_v1


def ocr_result(empty=False):
    # Constructed OCR only: primary assertions below execute the genuine adapter
    # and B2. No test double is represented as a real PaddleOCR inference result.
    regions = [] if empty else [
        ("SYNTHETIC MART", 20, 0, 180), ("DATE:", 10, 20, 45),
        ("2026-11-18", 70, 20, 100), ("MILK", 10, 45, 45),
        ("1", 110, 45, 10), ("x", 130, 45, 8), ("5.50", 155, 45, 38),
        ("5.50", 220, 45, 45), ("TOTAL", 130, 95, 55), ("5.50", 220, 95, 70),
    ]
    return {"rec_texts": [text for text, *_ in regions],
            "rec_boxes": [[x, y, x + width, y + 10] for _, x, y, width in regions],
            "rec_scores": [None if i % 2 else .875 for i in range(len(regions))]}


@contextmanager
def temporary_root():
    # Explicitly use OS temporary storage, never pytest's persistent test cache.
    with tempfile.TemporaryDirectory(prefix="pantryproof-l05-unit-") as directory:
        yield Path(directory)


def model_directories(root):
    directories = tuple(root / name for name in smoke._MODEL_NAMES)
    for name, directory in zip(smoke._MODEL_NAMES, directories):
        directory.mkdir()
        (directory / "inference.json").write_text('{"program":"synthetic-test-only"}')
        (directory / "inference.pdiparams").write_bytes(b"synthetic model test bytes")
        (directory / "inference.yml").write_text(f"Global:\n  model_name: {name}\n")
    return directories


@pytest.fixture
def mocked_run(monkeypatch):
    engine = Mock()
    engine.predict.return_value = [ocr_result()]
    created = []

    def create(path):
        path.write_bytes(b"fixed synthetic image stand-in for mocked unit test")
        created.append(path)
        return {"sha256": sha256(path.read_bytes()).hexdigest(), "dimensions": [1100, 700]}

    monkeypatch.setattr(smoke, "_runtime", lambda: {"test": "MOCKED_ENVIRONMENT"})
    preflight = Mock(return_value=([{"test": "MOCKED_MODEL"}], (Path("det"), Path("rec"))))
    factory = Mock(return_value=engine)
    monkeypatch.setattr(smoke, "_model_preflight", preflight)
    monkeypatch.setattr(smoke, "_load_engine", factory)
    monkeypatch.setattr(smoke, "_create_image", create)
    return SimpleNamespace(engine=engine, created=created, factory=factory, preflight=preflight)


@pytest.mark.parametrize("insufficient", [False, True])
@pytest.mark.parametrize("empty", [False, True])
def test_mocked_ocr_genuine_full_stack_and_exactly_once(mocked_run, insufficient, empty):
    original = ocr_result(empty)
    before = json.dumps(original)
    mocked_run.engine.predict.return_value = [original]
    captured = {}

    real_coordinate = s02.coordinate_synthetic_receipt_v0
    with patch.object(smoke.coordinator, "coordinate_synthetic_receipt_v0", side_effect=lambda **kw: invoke(real_coordinate, captured, kw)) as coordinate_spy, \
         patch.object(s02, "attach_gate_result", wraps=ocr_adapter.attach_gate_result) as attach, \
         patch.object(s02, "extract_b2", wraps=layout_b2.extract_b2) as b2, \
         patch.object(s02, "project_retained_b2_fixture_presentation_v1", wraps=s01.project_retained_b2_fixture_presentation_v1) as project:
        summary = smoke.run_smoke(insufficient=insufficient)
    assert summary["status"] == "PASS" and summary["cleanup"]
    assert summary["ocr_completed"] and summary["gate_calls"] == 1
    assert summary["stage_calls"] == dict.fromkeys(("adapter","coordinator","attachment","b2","projection"),1)
    assert summary["engine_cleanup"] == "PASS" and summary["temporary_cleanup"]
    assert coordinate_spy.call_count == attach.call_count == b2.call_count == project.call_count == 1
    mocked_run.engine.predict.assert_called_once()
    mocked_run.engine.close.assert_called_once()
    trace = captured["executed"].trace
    assert trace.adapted_source is captured["call"]["adapted_source"]
    assert asdict(trace.adapted_source) == captured["source_before"]
    assert trace.source_evidence.tokens is trace.adapted_source.tokens
    assert trace.source_evidence.provenance is trace.adapted_source.provenance
    assert trace.source_evidence.gate_result is trace.gate_result
    assert json.dumps(original) == before
    assert tuple(t.original_text for t in trace.adapted_source.tokens) == tuple(original["rec_texts"])
    assert tuple(t.raw_confidence for t in trace.adapted_source.tokens) == tuple(original["rec_scores"])
    if not empty:
        assert [(p.x, p.y) for p in trace.adapted_source.tokens[0].polygon] == [(20., 0.), (200., 0.), (200., 10.), (20., 10.)]
    dto = decode_and_validate_presentation_v1(captured["executed"].result,
        expected_request_id=smoke._REQUEST, expected_image_id=smoke._IMAGE, consumer_mode="FIXTURE")
    assert summary["v1_outcome"] == ("SOURCE_EVIDENCE_INSUFFICIENT" if insufficient else "RESULT_AVAILABLE")
    assert dto.source.provenance.content_sha256 is None
    if insufficient:
        assert dto.automatic_extraction is dto.receipt is dto.outcome.failure is None
        assert trace.b2_result.pre_resolution_disposition.gate_result is trace.gate_result
    else:
        assert trace.b2_result.receipt_output.source_evidence is trace.source_evidence
        assert all(f.native_confidence is None for f in dto.receipt.receipt_fields)
        if empty:
            assert dto.automatic_extraction.extraction_status == "FAILED"
    assert all(not path.exists() and not path.parent.exists() for path in mocked_run.created)
    assert "SYNTHETIC MART" not in json.dumps(summary)
    assert not any(key in summary for key in ("payload", "transcript", "evidence", "source_path"))


def invoke(function, captured, kwargs):
    captured["source_before"] = asdict(kwargs["adapted_source"])
    captured["call"] = kwargs
    captured["executed"] = function(**kwargs)
    return captured["executed"]


def test_observed_model_hashes_not_authentication():
    with temporary_root() as root:
        directories = model_directories(root)
        records, selected = smoke._model_preflight(directories)
        assert selected == directories
        assert [record["model"] for record in records] == list(smoke._MODEL_NAMES)
        for record, directory in zip(records, directories):
            assert record["verification"] == "LOCAL_READABLE_HASHED_NOT_AUTHENTICATED"
            for artifact in record["files"]:
                raw = (directory / artifact["file"]).read_bytes()
                assert artifact["bytes"] == len(raw)
                assert artifact["sha256"] == sha256(raw).hexdigest()
        assert str(root) not in json.dumps(records)


@pytest.mark.parametrize("filename", smoke._MODEL_FILES)
@pytest.mark.parametrize("damage", ["missing", "empty", "lfs"])
def test_invalid_artifact_stops_before_engine(filename, damage):
    with temporary_root() as root:
        directories = model_directories(root)
        path = directories[1] / filename
        if damage == "missing":
            path.unlink()
        else:
            path.write_bytes(b"" if damage == "empty" else b"version https://git-lfs.github.com/spec/v1\n")
        with pytest.raises((ValueError, OSError)):
            smoke._model_preflight(directories)


@pytest.mark.parametrize("damage", ["graph", "yaml", "name", "directory", "arity"])
def test_invalid_model_configuration(damage):
    with temporary_root() as root:
        directories = model_directories(root)
        if damage == "graph":
            (directories[0] / "inference.json").write_text("[]")
        elif damage == "yaml":
            (directories[0] / "inference.yml").write_text("[")
        elif damage == "name":
            (directories[0] / "inference.yml").write_text("Global:\n  model_name: another\n")
        elif damage == "directory":
            directories = (root / "absent", directories[1])
        else:
            directories = directories[:1]
        with pytest.raises(Exception):
            smoke._model_preflight(directories)


@pytest.mark.parametrize("stage,expected", [("runtime", "FAILED_RUNTIME_PREFLIGHT"), ("models", "BLOCKED_OFFLINE_MODEL_PREFLIGHT"),
    ("initialize", "FAILED_OCR_INITIALIZATION"), ("predict", "FAILED_OCR_INFERENCE"), ("close", "FAILED_ENGINE_CLEANUP")])
def test_faults_sanitized_and_resources_cleaned(mocked_run, monkeypatch, capsys, stage, expected):
    secret = "SECRET participant-001 file:///private/receipt.jpg OCR transcript"
    error = RuntimeError(secret)
    error.add_note(secret)
    if stage == "runtime":
        monkeypatch.setattr(smoke, "_runtime", Mock(side_effect=error))
    elif stage == "models":
        mocked_run.preflight.side_effect = error
    elif stage == "initialize":
        mocked_run.factory.side_effect = error
    else:
        getattr(mocked_run.engine, stage).side_effect = error
    summary = smoke.run_smoke()
    assert summary["status"] == expected
    assert summary["cleanup"] is (stage != "close")
    assert summary["temporary_cleanup"]
    assert secret not in json.dumps(summary)
    assert capsys.readouterr() == ("", "")
    if stage in ("runtime", "models"):
        mocked_run.factory.assert_not_called()
    if stage in ("runtime", "models", "initialize"):
        mocked_run.engine.predict.assert_not_called()
    else:
        mocked_run.engine.close.assert_called_once()
    assert all(not path.parent.exists() for path in mocked_run.created)


@pytest.mark.parametrize("returned", [None, [], [ocr_result(), ocr_result()], ["SECRET private transcript"], {"rec_texts": []}])
def test_incompatible_result_shape(mocked_run, returned):
    mocked_run.engine.predict.return_value = returned
    with patch.object(smoke.coordinator, "coordinate_synthetic_receipt_v0") as coordinated:
        result = smoke.run_smoke()
    assert result["status"] == "FAILED_OCR_RESULT_SHAPE" and result["cleanup"]
    coordinated.assert_not_called()
    mocked_run.engine.close.assert_called_once()


@pytest.mark.parametrize("key,value", [("rec_texts", [""]), ("rec_scores", [float("nan")]*10),
    ("rec_scores", [True]*10), ("rec_boxes", [[0,0,0,0]]*10), ("rec_boxes", None),
    ("rec_texts", ["wrong-length"]), ("rec_scores", [object()]*10)])
def test_unrepresentable_adapter_input_not_repaired(mocked_run, key, value):
    original = ocr_result()
    original[key] = value
    mocked_run.engine.predict.return_value = [original]
    with patch.object(smoke.coordinator, "coordinate_synthetic_receipt_v0") as coordinated:
        summary = smoke.run_smoke()
    assert summary["status"] == "FAILED_ADAPTER_OR_PRESENTATION"
    assert summary["cleanup"]
    coordinated.assert_not_called()


def test_missing_confidence_stays_missing(mocked_run):
    original = ocr_result()
    del original["rec_scores"]
    mocked_run.engine.predict.return_value = [original]
    with patch.object(smoke, "adapt_paddleocr_result", wraps=ocr_adapter.adapt_paddleocr_result) as adapt:
        summary = smoke.run_smoke()
    assert summary["status"] == "PASS" and not summary["confidence_supplied"]
    adapt.assert_called_once()
    assert original.get("rec_scores") is None


def test_s02_local_rejection_and_no_delivery_mapping(mocked_run):
    with patch.object(s02, "extract_b2", side_effect=RuntimeError("SECRET upstream")) as b2:
        summary = smoke.run_smoke()
    assert summary["status"] == "SAFE_LOCAL_REJECTION"
    assert summary["coordinator"] == "LOCAL_REJECTION" and summary["v1_outcome"] is None
    assert summary["gate_calls"] == 1 and summary["cleanup"]
    b2.assert_called_once()
    assert "SECRET" not in json.dumps(summary)


@pytest.mark.parametrize("fault", [KeyboardInterrupt, RuntimeError])
def test_interruption_and_failure_close_engine_and_cleanup(mocked_run, fault):
    mocked_run.engine.predict.side_effect = fault("SECRET")
    summary = smoke.run_smoke()
    assert summary["status"] == ("INTERRUPTED" if fault is KeyboardInterrupt else "FAILED_OCR_INFERENCE")
    assert summary["cleanup"]
    mocked_run.engine.close.assert_called_once()
    assert not mocked_run.created[0].parent.exists()


def test_scope_blocks_network_processes_and_outside_writes_and_restores():
    original = socket.socket.connect, subprocess.Popen, dict(os.environ), sys.dont_write_bytecode
    with temporary_root() as root:
        with smoke._offline_scope(root):
            assert os.environ["HF_HUB_OFFLINE"] == "1"
            assert os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] == "True"
            assert sys.dont_write_bytecode
            for action in (lambda: socket.create_connection(("example.invalid",443)),
                           lambda: socket.getaddrinfo("example.invalid",443),
                           lambda: subprocess.Popen(["forbidden"]),
                           lambda: (root.parent / "forbidden-l05.txt").write_bytes(b"not written")):
                with pytest.raises(RuntimeError):
                    action()
            (root / "permitted.txt").write_bytes(b"synthetic")
            with pytest.raises(RuntimeError):
                with smoke._offline_scope(root):
                    pass
        assert not (root.parent / "forbidden-l05.txt").exists()
    assert original == (socket.socket.connect, subprocess.Popen, dict(os.environ), sys.dont_write_bytecode)
    assert smoke._write_root is None


def test_fixed_generator_reused_without_real_ocr_import(monkeypatch):
    # Import the actual existing drawing function with only its unused OCR
    # imports replaced. Pillow drawing, font loading and PNG encoding are real.
    monkeypatch.setitem(sys.modules, "paddle", ModuleType("paddle"))
    monkeypatch.setitem(sys.modules, "paddleocr", SimpleNamespace(PaddleOCR=Mock()))
    monkeypatch.delitem(sys.modules, "scripts.ocr_smoke_test", raising=False)
    generator = importlib.import_module("scripts.ocr_smoke_test")
    monkeypatch.delitem(sys.modules, "scripts.ocr_smoke_test", raising=False)
    monkeypatch.setitem(sys.modules, "scripts.ocr_smoke_test", generator)
    with temporary_root() as root:
        first = smoke._create_image(root / "first.png")
        second = smoke._create_image(root / "second.png")
        assert first == second and first["dimensions"] == [1100,700]
        assert first["sha256"] == sha256((root / "first.png").read_bytes()).hexdigest()
        assert generator.RECEIPT_LINES == ("PANTRYPROOF TEST MART", "DATE: 2026-10-13",
            "MILK 2 x 5.50 11.00", "RICE 1 x 12.90 12.90", "TOTAL 23.90")


def test_engine_explicit_local_paths_optional_stages_off_and_resolver_restored(monkeypatch):
    factory = Mock(return_value=Mock())
    official = SimpleNamespace(get_model_path=Mock())
    original = official.get_model_path
    monkeypatch.setitem(sys.modules, "paddleocr", SimpleNamespace(PaddleOCR=factory))
    monkeypatch.setitem(sys.modules, "paddlex.inference.utils.official_models", SimpleNamespace(official_models=official))
    with temporary_root() as root:
        with smoke._offline_scope(root):
            engine = smoke._load_engine((root/"det",root/"rec"))
            assert engine is factory.return_value
            kwargs = factory.call_args.kwargs
            assert kwargs["text_detection_model_dir"] == str(root/"det")
            assert kwargs["text_recognition_model_dir"] == str(root/"rec")
            for flag in ("enable_mkldnn", "use_doc_orientation_classify", "use_doc_unwarping", "use_textline_orientation"):
                assert kwargs[flag] is False
            assert kwargs["device"] == "cpu"
            with pytest.raises(RuntimeError):
                official.get_model_path("missing")
        assert official.get_model_path is original


def test_main_rejects_arbitrary_images_and_emits_only_summary(monkeypatch, capsys):
    run = Mock(return_value={"status":"PASS","cleanup":True})
    monkeypatch.setattr(smoke, "run_smoke", run)
    assert smoke.main(["real-receipt.jpg"]) == 2
    run.assert_not_called()
    assert json.loads(capsys.readouterr().out) == {"status":"INVALID_ARGUMENTS"}
    assert smoke.main([]) == 0
    run.assert_called_once_with(insufficient=False)
    assert "PASS" in capsys.readouterr().out


def test_no_ocr_import_at_collection_or_unauthorized_stages(mocked_run):
    from pipeline import baseline_b1, baseline_b3, backend_receipt_execution_v0 as l01
    with patch.object(baseline_b1, "extract_b1", side_effect=AssertionError("B1 forbidden")), \
         patch.object(baseline_b3, "apply_b3", side_effect=AssertionError("B3 forbidden")), \
         patch.object(l01, "extract_adapted_receipt_v0", side_effect=AssertionError("L01 forbidden")), \
         patch.object(s01, "extract_b2_fixture_presentation_v1", side_effect=AssertionError("Second B2 forbidden")):
        assert smoke.run_smoke()["status"] == "PASS"


def test_model_preflight_failure_cannot_initialize_engine(mocked_run):
    mocked_run.preflight.side_effect = PermissionError("SECRET local model path")
    assert smoke.run_smoke()["status"] == "BLOCKED_OFFLINE_MODEL_PREFLIGHT"
    mocked_run.factory.assert_not_called()


def test_repeated_mocked_invocations_deterministic_bytes(mocked_run):
    first = smoke.run_smoke()
    second = smoke.run_smoke()
    assert first == second
    assert mocked_run.factory.call_count == mocked_run.engine.close.call_count == 2


def test_fixed_native_and_python_output_discarded(capsys):
    with smoke._quiet():
        print("SECRET OCR text")
        os.write(1,b"SECRET native output\n")
        os.write(2,b"SECRET native error\n")
    assert capsys.readouterr() == ("", "")


# D01/D02 regression evidence: direct API checks and simulated audit events
# are deliberately separate. No POSIX API is executed on Windows.
_EXPECTED_PROCESS_EVENTS = (
    "subprocess.Popen", "os.system", "os.spawn", "os.posix_spawn", "os.exec",
    "os.fork", "os.forkpty", "os.startfile", "os.startfile/2", "pty.spawn",
    "_winapi.CreateProcess",
)
_PROCESS_BLOCK = "NETWORK_DOWNLOAD_OR_SUBPROCESS_BLOCKED"


def caught_denial(operation, expected):
    with pytest.raises(RuntimeError, match="^(Offline operation blocked\\.|Non-temporary write blocked\\.)$"):
        operation()
    assert smoke._guard_failure == expected


@pytest.mark.parametrize("operation", ["network", "subprocess", "system", "write"])
def test_caught_guard_violation_invalidates_otherwise_successful_run(mocked_run, operation, capsys):
    unauthorized = []

    def predict(image_path):
        root = Path(image_path).parent
        if operation == "network":
            action = lambda: socket.create_connection(("example.invalid", 443))
            expected = _PROCESS_BLOCK
        elif operation == "subprocess":
            action = lambda: subprocess.Popen(["never-launched-l05"])
            expected = _PROCESS_BLOCK
        elif operation == "system":
            action = lambda: os.system("exit 0")
            expected = _PROCESS_BLOCK
        else:
            # A unique absent sibling outside the permitted root. No original
            # file is opened or changed, even if this regression were to fail.
            target = root.with_name(root.name + "-unauthorized.txt")
            assert not target.exists()
            unauthorized.append(target)
            action = lambda: target.write_text("SECRET OCR transcription")
            expected = "NON_TEMPORARY_WRITE_BLOCKED"
        caught_denial(action, expected)
        return [ocr_result()]

    mocked_run.engine.predict.side_effect = predict
    result = smoke.run_smoke()
    expected = "NON_TEMPORARY_WRITE_BLOCKED" if operation == "write" else _PROCESS_BLOCK
    assert result["status"] == "BLOCKED_OFFLINE_GUARD"
    assert result["guard_block"] == expected == smoke._guard_failure
    assert result["coordinator"] == "PASS"  # Swallowing never hides the denial.
    assert result["cleanup"] and result["temporary_cleanup"]
    assert result["engine_cleanup"] == "PASS"
    mocked_run.engine.close.assert_called_once()
    assert all(not path.exists() for path in unauthorized)
    assert all(not path.parent.exists() for path in mocked_run.created)
    assert "SECRET" not in json.dumps(result) and "example.invalid" not in json.dumps(result)
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("event", _EXPECTED_PROCESS_EVENTS)
def test_process_audit_event_simulation_denied(event):
    # sys.audit() verifies the active hook, not availability of a native API.
    # CPython v3.13.7 provides the native _winapi.CreateProcess audit event;
    # the runner also retains a scoped defensive direct-entry wrapper.
    with temporary_root() as root:
        with smoke._offline_scope(root):
            with pytest.raises(RuntimeError, match="^Offline operation blocked\\.$"):
                sys.audit(event)
            assert smoke._guard_failure == _PROCESS_BLOCK
        assert smoke._write_root is None


def test_direct_os_system_denied_and_globals_restored(capsys):
    original = (os.system, socket.socket.connect, subprocess.Popen,
                dict(os.environ), sys.dont_write_bytecode, tempfile.tempdir)
    with temporary_root() as root:
        with smoke._offline_scope(root):
            # Harmless shell built-in. RuntimeError must occur at the audit
            # event before the shell can run; no marker files are necessary.
            with pytest.raises(RuntimeError, match="^Offline operation blocked\\.$"):
                os.system("exit 0")
            assert smoke._guard_failure == _PROCESS_BLOCK
    assert original == (os.system, socket.socket.connect, subprocess.Popen,
                        dict(os.environ), sys.dont_write_bytecode, tempfile.tempdir)
    assert smoke._write_root is None
    assert capsys.readouterr() == ("", "")


def test_windows_createprocess_direct_boundary_and_restoration():
    assert sys.platform == "win32"  # The approved pinned test runtime.
    import _winapi

    original = _winapi.CreateProcess
    with temporary_root() as root:
        absent = str(root / "nonexistent-l05-process.exe")
        assert not Path(absent).exists()
        with smoke._offline_scope(root):
            assert _winapi.CreateProcess is not original
            with pytest.raises(RuntimeError, match="^Offline operation blocked\\.$"):
                _winapi.CreateProcess(absent, absent, None, None, False, 0,
                                      None, None, subprocess.STARTUPINFO())
            assert smoke._guard_failure == _PROCESS_BLOCK
        assert _winapi.CreateProcess is original


@pytest.mark.parametrize("api", ["spawnv", "spawnve", "execv"])
def test_applicable_windows_process_apis_block_before_execution(api):
    assert hasattr(os, api)
    with temporary_root() as root:
        absent = str(root / "nonexistent-l05-process.exe")
        with smoke._offline_scope(root):
            with pytest.raises(RuntimeError, match="^Offline operation blocked\\.$"):
                if api == "spawnv":
                    os.spawnv(os.P_WAIT, absent, [absent])
                elif api == "spawnve":
                    os.spawnve(os.P_WAIT, absent, [absent], {})
                else:
                    os.execv(absent, [absent])
            assert smoke._guard_failure == _PROCESS_BLOCK


@pytest.mark.parametrize("api", ["connect", "connect_ex", "sendto", "dns", "popen"])
def test_existing_network_and_popen_direct_guards(api):
    with temporary_root() as root:
        with smoke._offline_scope(root):
            with socket.socket() as stream:
                action = {
                    "connect": lambda: stream.connect(("127.0.0.1", 9)),
                    "connect_ex": lambda: stream.connect_ex(("127.0.0.1", 9)),
                    "sendto": lambda: stream.sendto(b"synthetic", ("127.0.0.1", 9)),
                    "dns": lambda: socket.getaddrinfo("example.invalid", 443),
                    "popen": lambda: subprocess.Popen([str(root/"nonexistent-l05.exe")]),
                }[api]
                caught_denial(action, _PROCESS_BLOCK)
            (root / "permitted.txt").write_text("synthetic only")
            assert (root / "permitted.txt").read_text() == "synthetic only"


@pytest.mark.parametrize("failure,expected", [
    ("initialize", "FAILED_OCR_INITIALIZATION"), ("inference", "FAILED_OCR_INFERENCE"),
    ("engine_cleanup", "FAILED_ENGINE_CLEANUP"), ("temporary_cleanup", "CLEANUP_FAILED"),
    ("interrupt", "INTERRUPTED"), ("local", "BLOCKED_OFFLINE_GUARD"),
])
def test_guard_record_survives_failure_cleanup_and_interruption_precedence(mocked_run, monkeypatch, failure, expected):
    tracked_roots = []
    retained_temporary = []
    real_temporary = tempfile.TemporaryDirectory

    if failure == "temporary_cleanup":
        @contextmanager
        def temporary_cleanup_failure(*args, **kwargs):
            # Keep the owned TemporaryDirectory alive until our test's finally
            # removes it. Simulate cleanup failure without permissions changes.
            owned = real_temporary(*args, **kwargs)
            retained_temporary.append(owned)
            try:
                yield owned.name
            finally:
                raise OSError("SECRET temporary cleanup detail")
        monkeypatch.setattr(smoke.tempfile, "TemporaryDirectory", temporary_cleanup_failure)

    def denied():
        caught_denial(lambda: socket.getaddrinfo("example.invalid", 443), _PROCESS_BLOCK)

    def initialize(directories):
        if failure == "initialize":
            denied()
            raise RuntimeError("SECRET initialization detail")
        return mocked_run.engine

    def predict(image_path):
        tracked_roots.append(Path(image_path).parent)
        denied()
        if failure == "inference":
            raise RuntimeError("SECRET inference detail")
        if failure == "interrupt":
            raise KeyboardInterrupt("SECRET interrupted detail")
        return [ocr_result()]

    mocked_run.factory.side_effect = initialize
    mocked_run.engine.predict.side_effect = predict
    if failure == "engine_cleanup":
        mocked_run.engine.close.side_effect = RuntimeError("SECRET engine cleanup detail")
    if failure == "local":
        monkeypatch.setattr(s02, "extract_b2", Mock(side_effect=RuntimeError("SECRET B2 detail")))
    try:
        result = smoke.run_smoke()
        assert result["status"] == expected
        assert result["guard_block"] == smoke._guard_failure == _PROCESS_BLOCK
        assert result["cleanup"] is (failure not in ("engine_cleanup", "temporary_cleanup"))
        assert "SECRET" not in json.dumps(result)
        assert "example.invalid" not in json.dumps(result)
        if failure == "initialize":
            mocked_run.engine.close.assert_not_called()
        else:
            mocked_run.engine.close.assert_called_once()
        if failure != "temporary_cleanup":
            assert all(not root.exists() for root in tracked_roots)
    finally:
        for owned in retained_temporary:
            owned.cleanup()
    assert all(not root.exists() for root in tracked_roots)
    assert smoke._write_root is None


@pytest.mark.parametrize("status", ["BLOCKED_OFFLINE_GUARD", "PASS", "SAFE_LOCAL_REJECTION",
                                   "FAILED_OCR_INFERENCE", "CLEANUP_FAILED", "INTERRUPTED"])
def test_main_nonzero_for_recorded_guard_failure_even_with_controlled_success_status(monkeypatch, capsys, status):
    monkeypatch.setattr(smoke, "run_smoke", Mock(return_value={
        "status":status, "cleanup":True, "guard_block":_PROCESS_BLOCK}))
    assert smoke.main([]) == 1
    assert json.loads(capsys.readouterr().out)["guard_block"] == _PROCESS_BLOCK


def test_guard_reset_only_at_new_invocation_and_sequential_runs(mocked_run):
    def caught_network(image):
        caught_denial(lambda: socket.getaddrinfo("example.invalid",443), _PROCESS_BLOCK)
        return [ocr_result()]
    mocked_run.engine.predict.side_effect = caught_network
    first = smoke.run_smoke()
    assert first["status"] == "BLOCKED_OFFLINE_GUARD" and first["guard_block"] == _PROCESS_BLOCK
    mocked_run.engine.predict.side_effect = None
    second = smoke.run_smoke()
    assert second["status"] == "PASS" and "guard_block" not in second
    assert smoke._guard_failure is None and second["cleanup"]
    assert mocked_run.engine.close.call_count == 2


def test_explicit_export_retains_original_coordinator_bytes_for_both_runs(mocked_run, monkeypatch, capsys):
    originals = []
    real_coordinate = s02.coordinate_synthetic_receipt_v0

    def capture(**kwargs):
        result = real_coordinate(**kwargs)
        originals.append(result.result)
        return result

    monkeypatch.setattr(s02, "coordinate_synthetic_receipt_v0", capture)
    with temporary_root() as root:
        evidence = root / "evidence"
        monkeypatch.setattr(smoke, "_EVIDENCE_DIRECTORY", evidence)
        for args in (["--export-evidence"], ["--insufficient", "--export-evidence"]):
            assert smoke.main(args) == 0
            safe = json.loads(capsys.readouterr().out)
            exported = evidence / safe["evidence_export"]["filename"]
            assert exported.read_bytes() == originals[-1]
            assert safe["cleanup"] and safe["engine_cleanup"] == "PASS"
        manifest = json.loads((evidence / "l05-real-ocr-payload-manifest.json").read_bytes())
        assert len(manifest["executions"]) == 2
        for i, name in enumerate(("l05-real-ocr-sufficient-v1.json", "l05-real-ocr-insufficient-v1.json")):
            record = manifest["executions"][name]
            assert record["sha256"] == sha256(originals[i]).hexdigest()
            assert record["bytes"] == len(originals[i])
            assert record["consumer_mode"] == "FIXTURE" and record["exit_code"] == 0
            assert record["offline_guard"] == "PASS"
        before = {p.name: p.read_bytes() for p in evidence.iterdir()}
        assert smoke.main(["--export-evidence"]) == 1
        assert json.loads(capsys.readouterr().out)["status"] == "FAILED_EVIDENCE_EXPORT"
        assert {p.name: p.read_bytes() for p in evidence.iterdir()} == before


@pytest.mark.parametrize("failure", ["guard", "engine_cleanup"])
def test_failed_execution_exports_no_payload(mocked_run, monkeypatch, capsys, failure):
    def predict(image):
        caught_denial(lambda: os.system("exit 0"), _PROCESS_BLOCK)
        return [ocr_result()]

    if failure == "guard":
        mocked_run.engine.predict.side_effect = predict
    else:
        mocked_run.engine.close.side_effect = RuntimeError("SECRET cleanup")
    with temporary_root() as root:
        evidence = root / "evidence"
        monkeypatch.setattr(smoke, "_EVIDENCE_DIRECTORY", evidence)
        assert smoke.main(["--export-evidence"]) == 1
        result = json.loads(capsys.readouterr().out)
        assert result["status"] != "PASS" and "SECRET" not in json.dumps(result)
        assert not evidence.exists()


def test_default_execution_does_not_create_evidence(mocked_run, monkeypatch, capsys):
    with temporary_root() as root:
        evidence = root / "evidence"
        monkeypatch.setattr(smoke, "_EVIDENCE_DIRECTORY", evidence)
        assert smoke.main([]) == 0
        assert json.loads(capsys.readouterr().out)["status"] == "PASS"
        assert not evidence.exists()


@pytest.mark.parametrize("fail", [False, True])
def test_exact_optional_ccache_probe_unavailable_and_restored(fail, paddle_ccache_lookup):
    original = subprocess.check_output
    with temporary_root() as root:
        with smoke._offline_scope(root):
            with patch.object(subprocess, "Popen", side_effect=AssertionError("Must not create a process.")) as popen:
                with pytest.raises(RuntimeError) if fail else nullcontext():
                    with smoke._optional_ccache_probe() as observation:
                        with pytest.raises(subprocess.CalledProcessError) as caught:
                            paddle_ccache_lookup()
                        assert caught.value.returncode != 0
                        assert caught.value.output is None
                        assert observation == {
                            "optional_ccache_probe": "DISABLED_FOR_SYNTHETIC_CPU_INFERENCE",
                            "optional_ccache_probe_count": 1,
                            "optional_nvcc_probe": "DISABLED_FOR_SYNTHETIC_CPU_INFERENCE",
                            "optional_nvcc_probe_count": 0,
                        }
                        assert smoke._guard_failure is None
                        if fail:
                            raise RuntimeError("Synthetic import failure")
                popen.assert_not_called()
            assert subprocess.check_output is original
    assert subprocess.check_output is original


@pytest.mark.parametrize("args,options", [
    ((["other", "ccache"],), {}),
    ((["where", "nvcc"],), {}),
    ((["where", "ccache", "extra"],), {}),
    ((["where", "ccache"], 0), {}),
    ((("where", "ccache"),), {}),
    (("where ccache",), {}),
    ((["WHERE", "ccache"],), {}),
    ((["where", "ccache"],), {"shell": True}),
    ((["where", "ccache"],), {"shell": False}),
    ((["where", "ccache"],), {"text": True}),
    ((["where", "ccache"],), {"cwd": "TEMP_ROOT"}),
    ((), {"args": ["where", "ccache"]}),
])
def test_optional_probe_mismatches_keep_original_guard(args, options):
    with temporary_root() as root:
        options = dict(options)
        if options.get("cwd") == "TEMP_ROOT":
            options["cwd"] = str(root)
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            caught_denial(lambda: subprocess.check_output(*args, **options), _PROCESS_BLOCK)
            assert observation["optional_ccache_probe_count"] == 0
    assert smoke._guard_failure == _PROCESS_BLOCK


def test_optional_probe_outside_scope_is_still_denied():
    original = subprocess.check_output
    with temporary_root() as root:
        with smoke._offline_scope(root):
            caught_denial(lambda: subprocess.check_output(["where", "ccache"]), _PROCESS_BLOCK)
    assert subprocess.check_output is original


def test_optional_probe_never_clears_an_existing_violation(paddle_ccache_lookup):
    with temporary_root() as root:
        with smoke._offline_scope(root):
            caught_denial(lambda: socket.getaddrinfo("example.invalid",443), _PROCESS_BLOCK)
            with smoke._optional_ccache_probe():
                with pytest.raises(subprocess.CalledProcessError):
                    paddle_ccache_lookup()
                assert smoke._guard_failure == _PROCESS_BLOCK


@pytest.mark.parametrize("failure", ["none", "import", "initialize", "inference", "cleanup", "interrupt"])
def test_initialization_probe_scope_restored_before_inference_and_on_failure(mocked_run, failure, paddle_ccache_lookup):
    original = subprocess.check_output
    calls = []

    def initialize(directories):
        assert subprocess.check_output is not original
        with pytest.raises(subprocess.CalledProcessError):
            paddle_ccache_lookup()
        calls.append("probe")
        if failure == "import":
            raise ImportError("Synthetic unavailable import")
        if failure == "initialize":
            raise RuntimeError("Synthetic initialization failure")
        return mocked_run.engine

    def predict(image):
        assert subprocess.check_output is original
        if failure == "inference":
            raise RuntimeError("Synthetic inference failure")
        if failure == "interrupt":
            raise KeyboardInterrupt()
        return [ocr_result()]

    def close():
        assert subprocess.check_output is original
        if failure == "cleanup":
            raise RuntimeError("Synthetic cleanup failure")

    mocked_run.factory.side_effect = initialize
    mocked_run.engine.predict.side_effect = predict
    mocked_run.engine.close.side_effect = close
    result = smoke.run_smoke()
    assert subprocess.check_output is original
    assert calls == ["probe"]
    assert result["optional_ccache_probe_count"] == 1
    assert "guard_block" not in result and smoke._guard_failure is None
    assert result["status"] == {
        "none": "PASS", "import": "FAILED_OCR_INITIALIZATION",
        "initialize": "FAILED_OCR_INITIALIZATION", "inference": "FAILED_OCR_INFERENCE",
        "cleanup": "FAILED_ENGINE_CLEANUP", "interrupt": "INTERRUPTED",
    }[failure]


@pytest.mark.parametrize("command", [["where", "ccache"], ["where", "nvcc"], ["other", "ccache"]])
def test_caught_unrelated_initialization_probe_remains_nonpass(mocked_run, monkeypatch, capsys, command):
    original = subprocess.check_output

    def initialize(directories):
        caught_denial(lambda: subprocess.check_output(command), _PROCESS_BLOCK)
        return mocked_run.engine

    mocked_run.factory.side_effect = initialize
    result = smoke.run_smoke()
    assert subprocess.check_output is original
    assert result["status"] == "BLOCKED_OFFLINE_GUARD"
    assert result["guard_block"] == _PROCESS_BLOCK
    assert result["optional_ccache_probe_count"] == 0
    assert result["cleanup"]
    monkeypatch.setattr(smoke, "run_smoke", Mock(return_value=result))
    assert smoke.main([]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "BLOCKED_OFFLINE_GUARD"


def test_optional_probe_sequential_invocations_do_not_leak(mocked_run, paddle_ccache_lookup):
    original = subprocess.check_output

    def initialize(directories):
        with pytest.raises(subprocess.CalledProcessError):
            paddle_ccache_lookup()
        return mocked_run.engine

    mocked_run.factory.side_effect = initialize
    first, second = smoke.run_smoke(), smoke.run_smoke()
    assert first["status"] == second["status"] == "PASS"
    assert first["optional_ccache_probe_count"] == second["optional_ccache_probe_count"] == 1
    assert subprocess.check_output is original and smoke._guard_failure is None


@pytest.fixture
def paddle_nvcc_lookup(monkeypatch):
    # A mock of the documented caller only. It opens a genuine OS NUL stream;
    # real Paddle discovery is exercised by the separate offline OCR commands.
    module = ModuleType("paddle.utils.cpp_extension.extension_utils")
    namespace = module.__dict__
    namespace.update(os=os, subprocess=subprocess)
    exec(compile(
        "def find_cuda_home(args=None, options=None, destination=None, extra=(), mode='w', close=False, path=None, forge_name=False):\n"
        "    with open(os.devnull if path is None else path, mode) as devnull:\n"
        "        if forge_name: devnull.buffer.raw.name = os.devnull\n"
        "        if close: devnull.close()\n"
        "        command = ['where', 'nvcc'] if args is None else args\n"
        "        keywords = {'stderr': devnull} if options is None else dict(options)\n"
        "        if destination is not None: keywords['stderr'] = destination\n"
        "        return subprocess.check_output(command, *extra, **keywords)\n",
        "<synthetic-paddle-nvcc-caller>", "exec"), namespace)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return module.find_cuda_home


@pytest.mark.parametrize("repeat", [1, 2])
def test_exact_nvcc_verified_nul_preempted_without_process(paddle_nvcc_lookup, repeat):
    original = subprocess.check_output
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            with patch.object(subprocess, "Popen", side_effect=AssertionError("No process allowed.")) as popen:
                for _ in range(repeat):
                    with pytest.raises(subprocess.CalledProcessError) as caught:
                        paddle_nvcc_lookup()
                    assert caught.value.returncode != 0 and caught.value.output is None
                popen.assert_not_called()
            assert observation["optional_nvcc_probe_count"] == repeat
            assert observation["optional_ccache_probe_count"] == 0
            assert observation["optional_nvcc_probe"] == "DISABLED_FOR_SYNTHETIC_CPU_INFERENCE"
            assert smoke._guard_failure is None
    assert subprocess.check_output is original


@pytest.mark.parametrize("command", [
    ["where", "nvcc", "extra"], ["WHERE", "nvcc"], ["where", "NVCC"],
    ["other", "nvcc"], ["where", "ccache"], ("where", "nvcc"),
])
def test_nvcc_command_variants_not_optional(paddle_nvcc_lookup, command):
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            caught_denial(lambda: paddle_nvcc_lookup(args=command), _PROCESS_BLOCK)
            assert observation["optional_nvcc_probe_count"] == observation["optional_ccache_probe_count"] == 0


def test_nvcc_list_and_string_subclasses_not_optional(paddle_nvcc_lookup):
    class Command(list): pass
    class Word(str): pass
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            for command in (Command(["where","nvcc"]), [Word("where"),"nvcc"]):
                caught_denial(lambda: paddle_nvcc_lookup(args=command), _PROCESS_BLOCK)
            assert observation["optional_nvcc_probe_count"] == 0


@pytest.mark.parametrize("options", [
    {}, {"shell":True}, {"shell":False}, {"cwd":"TEMP_ROOT"},
    {"text":True}, {"env":{}}, {"stderr":subprocess.DEVNULL},
    {"stderr":subprocess.STDOUT},
])
def test_nvcc_keyword_variants_not_optional(paddle_nvcc_lookup, options):
    with temporary_root() as root:
        with open(os.devnull,"w") as external:
            keywords = dict(options)
            if keywords.get("cwd") == "TEMP_ROOT":
                keywords["cwd"] = str(root)
            if "stderr" not in keywords and keywords:
                keywords["stderr"] = external
            with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
                caught_denial(lambda: paddle_nvcc_lookup(options=keywords), _PROCESS_BLOCK)
                assert observation["optional_nvcc_probe_count"] == 0


@pytest.mark.parametrize("kind", ["file", "readonly_nul", "binary_nul", "other_nul"])
def test_nvcc_stderr_must_be_owned_writable_text_nul(paddle_nvcc_lookup, kind):
    with temporary_root() as root:
        if kind == "file":
            target = open(root/"synthetic-stderr.txt","w")
        elif kind == "readonly_nul":
            target = open(os.devnull,"r")
        elif kind == "binary_nul":
            target = open(os.devnull,"wb")
        else:
            target = open(os.devnull,"w")
        with target:
            with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
                caught_denial(lambda: paddle_nvcc_lookup(destination=target), _PROCESS_BLOCK)
                assert observation["optional_nvcc_probe_count"] == 0


def test_direct_nvcc_valid_nul_without_paddle_ownership_is_denied():
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            with open(os.devnull,"w") as sink:
                caught_denial(lambda: subprocess.check_output(["where","nvcc"],stderr=sink),_PROCESS_BLOCK)
            assert observation["optional_nvcc_probe_count"] == 0


def test_nvcc_outside_initialization_scope_stays_denied(paddle_nvcc_lookup):
    with temporary_root() as root:
        with smoke._offline_scope(root):
            caught_denial(paddle_nvcc_lookup,_PROCESS_BLOCK)


@pytest.mark.parametrize("failure", ["none", "initialize", "inference", "cleanup", "interrupt"])
def test_nvcc_scope_restoration_and_stage_continuity(mocked_run,paddle_nvcc_lookup,failure,paddle_ccache_lookup):
    original = subprocess.check_output
    def initialize(directories):
        assert subprocess.check_output is not original
        with pytest.raises(subprocess.CalledProcessError):
            paddle_nvcc_lookup()
        with pytest.raises(subprocess.CalledProcessError):
            paddle_ccache_lookup()
        if failure == "initialize": raise RuntimeError("Synthetic initialization")
        return mocked_run.engine
    def predict(image):
        assert subprocess.check_output is original
        if failure == "inference": raise RuntimeError("Synthetic inference")
        if failure == "interrupt": raise KeyboardInterrupt()
        return [ocr_result()]
    def close():
        assert subprocess.check_output is original
        if failure == "cleanup": raise RuntimeError("Synthetic cleanup")
    mocked_run.factory.side_effect=initialize
    mocked_run.engine.predict.side_effect=predict
    mocked_run.engine.close.side_effect=close
    result=smoke.run_smoke()
    assert result["status"]=={"none":"PASS","initialize":"FAILED_OCR_INITIALIZATION",
        "inference":"FAILED_OCR_INFERENCE","cleanup":"FAILED_ENGINE_CLEANUP","interrupt":"INTERRUPTED"}[failure]
    assert result["optional_nvcc_probe_count"]==result["optional_ccache_probe_count"]==1
    assert "guard_block" not in result and subprocess.check_output is original
    if failure=="none":
        assert result["stage_calls"]==dict.fromkeys(("adapter","coordinator","attachment","b2","projection"),1)
        assert result["gate_calls"]==1 and result["cleanup"]


def test_nvcc_preemption_never_erases_prior_guard_violation(paddle_nvcc_lookup):
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe():
            caught_denial(lambda: os.system("exit 0"),_PROCESS_BLOCK)
            with pytest.raises(subprocess.CalledProcessError):
                paddle_nvcc_lookup()
            assert smoke._guard_failure==_PROCESS_BLOCK


def test_nvcc_sequential_runs_restore_original_and_reset_counts(mocked_run,paddle_nvcc_lookup):
    original=subprocess.check_output
    def initialize(directories):
        with pytest.raises(subprocess.CalledProcessError):paddle_nvcc_lookup()
        return mocked_run.engine
    mocked_run.factory.side_effect=initialize
    first,second=smoke.run_smoke(),smoke.run_smoke()
    assert first["status"]==second["status"]=="PASS"
    assert first["optional_nvcc_probe_count"]==second["optional_nvcc_probe_count"]==1
    assert subprocess.check_output is original and smoke._guard_failure is None

def test_nvcc_extra_positional_argument_not_optional(paddle_nvcc_lookup):
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            caught_denial(lambda:paddle_nvcc_lookup(extra=(0,)),_PROCESS_BLOCK)
            assert observation["optional_nvcc_probe_count"]==0


@pytest.mark.parametrize("mode",["r","wb"])
def test_owned_nul_must_be_writable_text_mode(paddle_nvcc_lookup,mode):
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            caught_denial(lambda:paddle_nvcc_lookup(mode=mode),_PROCESS_BLOCK)
            assert observation["optional_nvcc_probe_count"]==0


def test_owned_closed_nul_is_not_optional(paddle_nvcc_lookup):
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            # Popen rejects the closed descriptor before any process audit event.
            # This is argument rejection, not a preempted optional lookup.
            with pytest.raises(ValueError):
                paddle_nvcc_lookup(close=True)
            assert observation["optional_nvcc_probe_count"]==0


def test_regular_file_named_as_nul_still_rejected_by_handle(paddle_nvcc_lookup):
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            caught_denial(lambda:paddle_nvcc_lookup(path=root/"synthetic-file.txt",forge_name=True),_PROCESS_BLOCK)
            assert observation["optional_nvcc_probe_count"]==0

# D03: synthetic runtime-object ownership fixtures; actual installed Paddle is
# verified separately by the genuine offline OCR CLI executions.
@pytest.fixture
def paddle_ccache_lookup(monkeypatch, paddle_nvcc_lookup):
    module = sys.modules["paddle.utils.cpp_extension.extension_utils"]
    exec(compile(
        "def find_ccache_home(command=None, options=None, extra=()):\n"
        "    return subprocess.check_output(['where', 'ccache'] if command is None else command, *extra, **({} if options is None else options))\n",
        "<synthetic-paddle-ccache-caller>", "exec"), module.__dict__)
    return module.find_ccache_home


@pytest.mark.parametrize("fail", [False, True])
def test_direct_ccache_call_is_denied_and_restored(fail):
    # The old direct-call success assumption is explicitly rejected.
    original = subprocess.check_output
    with temporary_root() as root:
        with smoke._offline_scope(root):
            with pytest.raises(RuntimeError) if fail else nullcontext():
                with smoke._optional_ccache_probe() as observation:
                    caught_denial(lambda: subprocess.check_output(["where", "ccache"]), _PROCESS_BLOCK)
                    assert observation["optional_ccache_probe_count"] == 0
                    if fail:
                        raise RuntimeError("Synthetic import failure")
            assert subprocess.check_output is original
    assert subprocess.check_output is original and smoke._guard_failure == _PROCESS_BLOCK


@pytest.mark.parametrize("kind", [
    "missing_module", "nonmodule", "module_subclass", "missing_function",
    "nonfunction", "different_function", "same_code_foreign_globals",
    "same_name", "same_filename", "wrapper",
])
def test_ccache_ownership_spoofing_remains_guarded(monkeypatch, paddle_ccache_lookup, kind):
    from types import FunctionType
    name = "paddle.utils.cpp_extension.extension_utils"
    module = sys.modules[name]
    caller = paddle_ccache_lookup
    if kind == "missing_module":
        monkeypatch.delitem(sys.modules, name)
    elif kind == "nonmodule":
        monkeypatch.setitem(sys.modules, name, SimpleNamespace(find_ccache_home=caller))
    elif kind == "module_subclass":
        class Module(ModuleType): pass
        replacement = Module(name)
        replacement.__dict__.update(module.__dict__)
        monkeypatch.setitem(sys.modules, name, replacement)
    elif kind == "missing_function":
        monkeypatch.delattr(module, "find_ccache_home")
    elif kind == "nonfunction":
        monkeypatch.setattr(module, "find_ccache_home", Mock(wraps=caller))
    elif kind == "different_function":
        monkeypatch.setattr(module, "find_ccache_home", lambda: None)
    elif kind == "same_code_foreign_globals":
        # Code matches the registered function, globals belong to a different
        # dictionary. This must fail independently of code-object equality.
        caller = FunctionType(caller.__code__, dict(module.__dict__),
                              caller.__name__, caller.__defaults__)
        monkeypatch.setattr(module, "find_ccache_home", caller)
    elif kind in ("same_name", "same_filename"):
        namespace = {"subprocess": subprocess}
        exec(compile("def find_ccache_home():\n    return subprocess.check_output(['where', 'ccache'])\n",
                     paddle_ccache_lookup.__code__.co_filename, "exec"), namespace)
        caller = namespace["find_ccache_home"]
        if kind == "same_filename":
            caller.__name__ = paddle_ccache_lookup.__name__
            caller.__qualname__ = paddle_ccache_lookup.__qualname__
    else:
        # Register a wrapper but invoke the old function directly: same module
        # globals do not substitute for the registered code object's identity.
        def wrapper():
            return paddle_ccache_lookup()
        monkeypatch.setattr(module, "find_ccache_home", wrapper)
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            caught_denial(caller, _PROCESS_BLOCK)
            assert observation["optional_ccache_probe_count"] == 0


@pytest.mark.parametrize("pin", ["platform", "implementation", "python", "paddle"])
def test_ccache_requires_every_runtime_pin(monkeypatch, paddle_ccache_lookup, pin):
    if pin == "platform":
        monkeypatch.setattr(sys, "platform", "not-windows")
    elif pin == "implementation":
        monkeypatch.setattr(smoke.platform, "python_implementation", lambda: "not-CPython")
    elif pin == "python":
        monkeypatch.setattr(sys, "version_info", (3, 13, 6))
    else:
        monkeypatch.setattr(smoke, "version", lambda name: "3.3.0")
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            caught_denial(paddle_ccache_lookup, _PROCESS_BLOCK)
            assert observation["optional_ccache_probe_count"] == 0


@pytest.mark.parametrize("command,options,extra", [
    (["where", "ccache", "extra"], {}, ()),
    (["WHERE", "ccache"], {}, ()),
    (["where", "CCACHE"], {}, ()),
    (("where", "ccache"), {}, ()),
    (["where", "ccache"], {"shell": False}, ()),
    (["where", "ccache"], {"text": True}, ()),
    (["where", "ccache"], {}, (0,)),
])
def test_owned_ccache_keeps_exact_argument_restrictions(paddle_ccache_lookup, command, options, extra):
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            caught_denial(lambda: paddle_ccache_lookup(command, options, extra), _PROCESS_BLOCK)
            assert observation["optional_ccache_probe_count"] == 0


def test_owned_ccache_rejects_builtin_subclasses(paddle_ccache_lookup):
    class Command(list): pass
    class Word(str): pass
    with temporary_root() as root:
        with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
            for command in (Command(["where", "ccache"]), [Word("where"), "ccache"]):
                caught_denial(lambda: paddle_ccache_lookup(command), _PROCESS_BLOCK)
            assert observation["optional_ccache_probe_count"] == 0


@pytest.mark.parametrize("repeat", [1, 2])
def test_owned_ccache_records_each_preemption_without_underlying_call(paddle_ccache_lookup, repeat):
    # Verify delegation separately from process denial: genuine preemption must
    # not even invoke the original check_output callable.
    with patch.object(subprocess, "check_output", side_effect=AssertionError("No delegation")) as original:
        with smoke._optional_ccache_probe() as observation:
            for _ in range(repeat):
                with pytest.raises(subprocess.CalledProcessError) as caught:
                    paddle_ccache_lookup()
                assert caught.value.cmd == ["where", "ccache"]
                assert caught.value.returncode == 1 and caught.value.output is None
            assert observation["optional_ccache_probe_count"] == repeat
            original.assert_not_called()
        assert subprocess.check_output is original


def test_unrelated_ccache_is_forwarded_unchanged_to_original(paddle_ccache_lookup):
    command = ["where", "ccache"]
    with patch.object(subprocess, "check_output", side_effect=smoke._deny) as original:
        with temporary_root() as root:
            with smoke._offline_scope(root), smoke._optional_ccache_probe() as observation:
                caught_denial(lambda: subprocess.check_output(command), _PROCESS_BLOCK)
                original.assert_called_once_with(command)
                assert original.call_args.args[0] is command
                assert observation["optional_ccache_probe_count"] == 0

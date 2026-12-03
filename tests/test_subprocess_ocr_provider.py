"""Exercise the conventional backend without calling PaddleOCR or opening a listener."""
from hashlib import sha256
import json
from threading import Event
from time import monotonic

import pytest

from pipeline import backend_local_image_receipt_v0 as receipt
from pipeline import subprocess_ocr_provider as ocr
from pipeline.presentation_v1.local_image_projection_v0 import LocalImagePresentationContextV0
from scripts import dev_local_image_backend_v0 as bootstrap, serve_local_ocr as server
from tests.test_backend_local_image_receipt_v0 import _GENERATED_PNG, _payload
from tests.test_dev_local_image_backend_v0 import approved_export
from tests.test_operational_receipt_method_v1 import _select_proposed
from tests.test_real_receipt_http_service_v1 import _exchange, _memory_select, _response


def test_ordinary_worker_accepts_model_and_inference_timing(monkeypatch):
    def recognize(configuration, detector, recognizer, scratch, record):
        record("MODEL_INITIALIZED", seconds=1.0)
        record("OCR_INFERRED", seconds=0.5)

    monkeypatch.setattr(ocr, "_recognize", recognize)
    ocr.worker("config", "detector", "recognizer", "scratch")


def test_paddlex_metadata_does_not_cross_ocr_boundary():
    raw = {"rec_texts": ["MILK"], "rec_scores": [0.9],
           "rec_polys": [[[0, 0], [40, 0], [40, 20], [0, 20]]],
           "textline_orientation_angles": [-1], "doc_preprocessor_res": object()}
    payload = ocr.recognition_payload(raw, 100, 100)
    assert set(payload) == {"rec_texts", "rec_scores", "rec_polys"}
    with pytest.raises(ValueError):
        ocr.recognition_payload(raw, 10, 10)


def test_conventional_composition_returns_review_v1(monkeypatch, approved_export):
    provider = ocr.SubprocessOcrProvider("config", "detector", "recognizer")
    manifest, _ = approved_export
    _select_proposed(manifest, verified=False)
    method = bootstrap._load_proposed_method(manifest["receipt_method"])
    token = b"1" * 64
    raw = _payload("PANTRYPROOF TEST MART", split=True)
    raw["rec_scores"] = [0.91] * len(raw["rec_texts"])
    raw["rec_polys"] = [[[left, top], [right, top], [right, bottom], [left, bottom]]
                        for left, top, right, bottom in raw.pop("rec_boxes")]
    raw["textline_orientation_angles"] = [-1] * len(raw["rec_texts"])

    def recognize(frame, *_):
        return {"bgr8_sha256": frame.binding.bgr8_sha256,
                "payload": ocr.recognition_payload(raw, frame.binding.width, frame.binding.height)}

    def in_memory(service):
        _, body = _response(_exchange(service, _GENERATED_PNG, change={
            b"Authorization": b"Bearer " + token,
            b"Host": b"127.0.0.1:8765",
            b"X-Response-Schema": b"receipt-review-v1",
        }), 200)
        result = json.loads(body)
        assert result["schemaName"] == "receipt-review"
        assert result["review"]["methodReadiness"] == "NOT_READY"
        assert result["review"]["ocrEvidence"]["tokens"]

    monkeypatch.setattr(provider, "_run", recognize)
    monkeypatch.setattr(server.backend.http, "serve_development", in_memory)
    server.serve(provider, method, token)


def test_blocked_ordinary_child_is_stopped_and_reaped(monkeypatch, tmp_path):
    provider = ocr.SubprocessOcrProvider("config", "detector", "recognizer")
    monkeypatch.setattr(ocr, "_BOOT", "import time; time.sleep(30)")
    jobs = []
    popen = ocr.subprocess.Popen

    def remember(*args, **kwargs):
        child = popen(*args, **kwargs)
        jobs.append(child)
        return child

    monkeypatch.setattr(ocr.subprocess, "Popen", remember)
    presentation = LocalImagePresentationContextV0("req-a", "img-a", "rct-a", "test")
    request = receipt.LocalImageOcrRequestV0(presentation, "image/png", _GENERATED_PNG,
                                             sha256(_GENERATED_PNG).hexdigest(), "gat-a")
    cancel = Event()
    context = receipt.LocalImageProcessingContextV0(monotonic() + 1, cancel)
    frame, _, _ = ocr._prepare_frame(request, context)
    with pytest.raises(receipt.LocalImageProcessingRefusal, match="DEADLINE_EXCEEDED"):
        provider._run(frame, context, str(tmp_path))
    assert len(jobs) == 1
    assert jobs[0].poll() is not None and jobs[0].stdin.closed and jobs[0].stdout.closed
    assert not provider._quarantined


@pytest.mark.parametrize("with_font_cache", [False, True])
def test_ordinary_child_round_trip_preserves_raster_digest(monkeypatch, tmp_path, with_font_cache):
    cache = ("fontlist-v390.json", b'{"__class__":"FontManager"}') if with_font_cache else None
    provider = ocr.SubprocessOcrProvider(str(int(with_font_cache)), "detector", "recognizer",
                                         worker_font_cache=cache)
    monkeypatch.setattr(ocr, "_BOOT", """
import hashlib
import json
from pathlib import Path
import struct
import sys
cache = Path('mplconfigdir/fontlist-v390.json')
if sys.argv[3] == '1':
    assert json.loads(cache.read_bytes()) == {'__class__': 'FontManager'}
else:
    assert not cache.exists()
header = struct.Struct('>II32s')
width, height, expected = header.unpack(sys.stdin.buffer.read(header.size))
raster = sys.stdin.buffer.read()
assert len(raster) == width * height * 3
observed = hashlib.sha256(raster).digest()
assert observed == expected
print(json.dumps({'bgr8_sha256': observed.hex(), 'payload': {'rec_texts': []}}))
""")
    presentation = LocalImagePresentationContextV0("req-a", "img-a", "rct-a", "test")
    request = receipt.LocalImageOcrRequestV0(presentation, "image/png", _GENERATED_PNG,
                                             sha256(_GENERATED_PNG).hexdigest(), "gat-a")
    context = receipt.LocalImageProcessingContextV0(monotonic() + 5, Event())
    frame, _, _ = ocr._prepare_frame(request, context)
    output = provider._run(frame, context, str(tmp_path))
    assert output == {"bgr8_sha256": frame.binding.bgr8_sha256, "payload": {"rec_texts": []}}


def test_font_cache_preparation_is_optional(monkeypatch):
    def unavailable(*args, **kwargs):
        raise OSError("Font discovery unavailable")

    monkeypatch.setattr(ocr.subprocess, "run", unavailable)
    assert ocr.prepare_worker_font_cache() is None


_FIXTURE_WORKER = """
import json
from pathlib import Path
import struct
import sys
import time

sys.path[:0] = sys.argv[1:3]
from pipeline import subprocess_ocr_provider as provider

def recognize(configuration, detector, recognizer, scratch, record, *, capture_stderr=False):
    assert capture_stderr
    if configuration == "noisy":
        sys.stderr.buffer.write(b"PRIVATE-RECEIPT bearer " + b"f"*64 + b"\\n")
        sys.stderr.buffer.write(b"x" * (1024 * 1024))
        sys.stderr.buffer.write(b"\\nDLL load failed\\n")
        sys.stderr.buffer.flush()
    header = struct.Struct(">II32s")
    width, height, digest = header.unpack(sys.stdin.buffer.read(header.size))
    assert len(sys.stdin.buffer.read()) == width * height * 3
    record("MODEL_INITIALIZATION")
    if configuration == "init":
        raise ImportError("PRIVATE-RECEIPT")
    record("MODEL_INITIALIZED")
    record("OCR_INFERENCE")
    if configuration == "infer":
        raise RuntimeError("PRIVATE-RECEIPT")
    if configuration == "timeout":
        time.sleep(30)
    if configuration == "exit":
        raise SystemExit(17)
    record("OCR_INFERRED")
    record("RESULT_VALIDATION")
    if configuration == "normalize":
        raise ValueError("PRIVATE-RECEIPT")
    record("RESULT_NORMALIZED")
    if configuration == "bad-json":
        print("{bad")
        return
    result = dict(bgr8_sha256=digest.hex(), payload={
        "rec_texts": ["OATS"],
        "rec_scores": [0.9],
        "rec_polys": [[[0,0],[4,0],[4,2],[0,2]]],
    })
    if configuration == "unexpected-fields":
        result["unexpected"] = None
    print(json.dumps(result))
    record("RESULT_EMITTED")

provider._recognize = recognize
provider.worker(*sys.argv[3:])
"""


@pytest.mark.parametrize(("fixture", "refusal", "stage", "category"), [
    ("exit", "OCR_ENGINE_FAILURE", "WORKER_NONZERO_EXIT", None),
    ("init", "OCR_ENGINE_FAILURE", "MODEL_INITIALIZATION", "ImportError"),
    ("infer", "OCR_ENGINE_FAILURE", "OCR_INFERENCE", "RuntimeError"),
    ("normalize", "OCR_ENGINE_FAILURE", "RESULT_VALIDATION", "ValueError"),
    ("bad-json", "OCR_ENGINE_FAILURE", "WORKER_INVALID_JSON", None),
    ("unexpected-fields", "OCR_SOURCE_BINDING_MISMATCH", "UNEXPECTED_RESULT_FIELDS", None),
    ("timeout", "DEADLINE_EXCEEDED", "WORKER_INTERRUPTED", None),
    ("noisy", None, "PARENT_RESULT_VALIDATED", None),
    ("success", None, "PARENT_RESULT_VALIDATED", None),
])
def test_private_child_diagnostics(monkeypatch, tmp_path, fixture, refusal, stage, category):
    monkeypatch.setattr(ocr, "_BOOT", _FIXTURE_WORKER)
    jobs = []
    popen = ocr.subprocess.Popen

    def remember(*args, **kwargs):
        child = popen(*args, **kwargs)
        jobs.append(child)
        return child

    monkeypatch.setattr(ocr.subprocess, "Popen", remember)
    provider = ocr.SubprocessOcrProvider(fixture, "detector", "recognizer", diagnostics_dir=tmp_path)
    presentation = LocalImagePresentationContextV0("req-a", "img-a", "rct-a", "test")
    request = receipt.LocalImageOcrRequestV0(presentation, "image/png", _GENERATED_PNG,
                                             sha256(_GENERATED_PNG).hexdigest(), "gat-a")
    context = receipt.LocalImageProcessingContextV0(monotonic() + (3 if fixture == "timeout" else 12), Event())
    if refusal is None:
        assert provider(request, context).payload["rec_texts"] == ("OATS",)
    else:
        with pytest.raises(receipt.LocalImageProcessingRefusal, match=refusal):
            provider(request, context)

    path, = tmp_path.glob("ocr-worker-*.jsonl")
    raw = path.read_bytes()
    assert len(raw) <= ocr._TRACE_LIMIT
    assert not any(value in raw for value in (b"PRIVATE-RECEIPT", b"f"*64, b"OATS"))
    events = {row["stage"]: row for row in map(json.loads, raw.splitlines())}
    assert stage in events
    assert ("MODEL_INITIALIZED" in events) == (fixture != "init")
    assert ("OCR_INFERRED" in events) == (fixture not in {"exit", "init", "infer", "timeout"})
    assert ("RESULT_NORMALIZED" in events) == (fixture in {"bad-json", "unexpected-fields", "noisy", "success"})
    if category is not None:
        exception = events["WORKER_EXCEPTION"]
        assert exception["operation"] == stage
        assert exception["category"] == category
        assert exception["traceback"][-1][2] == "recognize"
    if fixture == "noisy":
        assert events["WORKER_STDERR"]["bytes_seen"] > 1024 * 1024
        assert events["WORKER_STDERR"]["truncated"]
        assert "DLL_LOAD_FAILED" in events["WORKER_STDERR"]["markers"]
    assert events["SCRATCH_CLEANUP"]["absent"]
    cleanup = events["CHILD_CLEANUP"]
    assert cleanup["duration_seconds"] >= 0
    assert cleanup["exit_code"] == (17 if fixture == "exit" else jobs[0].poll())
    assert cleanup["exit_code"] is not None and cleanup["pipes_closed"] and cleanup["io_stopped"]
    assert not provider._quarantined


def test_diagnostic_worker_failure_stays_private_in_review_response(monkeypatch, tmp_path, approved_export):
    monkeypatch.setattr(ocr, "_BOOT", _FIXTURE_WORKER)
    provider = ocr.SubprocessOcrProvider("init", "detector", "recognizer", diagnostics_dir=tmp_path)
    manifest, _ = approved_export
    _select_proposed(manifest, verified=False)
    method = bootstrap._load_proposed_method(manifest["receipt_method"])
    token = b"1" * 64
    with server.receipt_service(provider, method, token) as service:
        _, body = _response(_exchange(service, _GENERATED_PNG, change={
            b"Authorization": b"Bearer " + token,
            b"Host": b"127.0.0.1:8765",
            b"X-Response-Schema": b"receipt-review-v1",
        }), 200)

    response = json.loads(body)
    assert response["schemaName"] == "receipt-review"
    assert response["review"]["failure"]["code"] == "OCR_ENGINE_FAILURE"
    assert response["review"]["methodReadiness"] == "NOT_EVALUATED"
    assert all(value not in body for value in (b"ImportError", b"traceback", b"PRIVATE-RECEIPT", token))
    trace, = tmp_path.glob("ocr-worker-*.jsonl")
    assert b"ImportError" in trace.read_bytes()


# The test parent is a separate watchdog. Its outer job holds only the inert
# supervisor and that fixture's descendants. It never opens the inner job.
_TREE_FIXTURE = r"""
import json, os, pathlib, subprocess, sys, time
here = pathlib.Path.cwd()
def flag(name): return here / name
def wait(name):
    end = time.monotonic() + 12
    while not flag(name).exists():
        if time.monotonic() >= end: raise TimeoutError
        time.sleep(.01)
def spawn(role, stdio=False, flags=0):
    streams = {} if stdio else dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return subprocess.Popen([sys.executable, '-I', '-B', __file__, role, case], creationflags=flags | subprocess.DETACHED_PROCESS, **streams)
role, case = sys.argv[1:]
if role == 'grandchild':
    flag('grandchild').write_text(str(os.getpid()))
    time.sleep(18)
elif role == 'child':
    spawn('grandchild', case == 'pipes')
    flag('child').write_text(str(os.getpid()))
    time.sleep(18)
elif role == 'breakaway':
    flag('breakaway').write_text(str(os.getpid()))
    time.sleep(18)
else:
    flag('root').write_text(str(os.getpid()))
    if case in ('pipes', 'no-pipes', 'crash-tree', 'last-close'):
        spawn('child', case == 'pipes')
        try:
            escaped = spawn('breakaway', flags=subprocess.CREATE_BREAKAWAY_FROM_JOB)
        except OSError as exc:
            if exc.winerror != 5: raise
            flag('breakaway-denied').touch()
        wait('allow-root')
    if case in ('hung', 'cancel', 'overall', 'blocked-write'):
        time.sleep(18)
    header = sys.stdin.buffer.read(40)
    sys.stdin.buffer.read()
    print(json.dumps(dict(bgr8_sha256=header[8:].hex(), payload=dict(rec_texts=[],rec_scores=[],rec_polys=[]))), flush=True)
    sys.exit(7 if case in ('crash-tree','bad-exit') else 0)
"""

_SUPERVISOR_FIXTURE = r"""
import sys
sys.path[:0] = sys.argv[1:3]
import hashlib, json, os, pathlib, time
from threading import Event
from types import SimpleNamespace
from pipeline import subprocess_ocr_provider as mod
from pipeline.backend_local_image_receipt_v0 import LocalImageProcessingContextV0
case = sys.argv[3]
here = pathlib.Path.cwd()
observed = {}
start = time.monotonic()
cancel = Event()
budget = .8 if case in ('hung', 'overall') else 9
deadline = start + mod._BATCH_TEARDOWN_RESERVE + budget
window_ends = (deadline, deadline+20) if case == 'overall' else (deadline+20, deadline)
context = LocalImageProcessingContextV0(min(window_ends), cancel)
data = b'A' * (6*1024*1024 if case in ('blocked-write', 'cancel') else 3)
frame = SimpleNamespace(binding=SimpleNamespace(width=1,height=len(data)//3,bgr8_sha256=hashlib.sha256(data).hexdigest()),
                        packed_bgr8=data)
native = mod._BatchJob
class Observed(native):
    def configure(self):
        super().configure()
        observed.update(supervisor_outside=not self.member(self.api.GetCurrentProcess()), limits_read_back=True)
    def create(self,*args):
        observed['create_attempts'] = observed.get('create_attempts',0)+1
        super().create(*args)
        observed['root_pid'] = self.pi.pid
    def verify(self,exe):
        super().verify(exe)
        observed['verified_suspended'] = self.membership_verified and not (here/'root').exists()
        if case == 'partial': raise OSError
    def resume(self):
        super().resume()
        observed['resume_count_one'] = True
    def exited(self):
        if case in ('blocked-write','cancel') and (here/'root').exists(): cancel.set()
        if case in ('pipes','no-pipes','crash-tree','last-close') and not observed.get('tree'):
            names=['child','grandchild']
            if (here/'breakaway').exists(): names.append('breakaway')
            ready=all((here/name).exists() and (here/name).stat().st_size for name in names)
            if ready and ((here/'breakaway-denied').exists() or 'breakaway' in names):
                members={}
                for name in names:
                    pid=int((here/name).read_text())
                    handle=self.api.OpenProcess(0x1000,False,pid)
                    try: assert self.member(handle)
                    finally: self.api.CloseHandle(handle)
                    members[name]=pid
                observed.update(tree=members,breakaway='contained' if 'breakaway' in names else 'denied')
                if case=='last-close':
                    (here/'members.json').write_text(json.dumps(dict(root=self.pi.pid,**members)))
                    end=time.monotonic()+8
                    while not (here/'observer-ready').exists():
                        if time.monotonic()>end: raise TimeoutError
                        time.sleep(.01)
                    (here/'observed.json').write_text(json.dumps(observed))
                    os._exit(0)
                (here/'allow-root').touch()
        return super().exited()
    def accounting(self):
        counts=super().accounting()
        observed['last_active']=counts.active
        observed['total_processes']=counts.total
        if counts.active and counts.total>1: observed['observed_residual']=True
        return counts
    def finish(self,failed,threads,deadline):
        super().finish(failed,threads,deadline)
        observed.update(finished=True, pipes_closed=all(p.closed for p in self.parent_pipes),
                        io_stopped=not any(t.is_alive() for t in threads),root_exit_verified=bool(self.pi.process))
mod._BatchJob=Observed
cmd=[sys._base_executable,'-I','-B',str(here/'tree.py'),'root',case]
try:
    result=mod._batch_run(cmd,{k:os.environ[k] for k in os.environ if k.upper()!='PANTRYPROOF_RECEIPT_TOKEN'},
                          str(here),frame,context)
    assert result['bgr8_sha256']==frame.binding.bgr8_sha256
    observed['result']='accepted'
except mod.LocalImageProcessingRefusal as exc:
    observed['result']=exc.code
except OSError:
    observed['result']='refused'
observed['elapsed']=time.monotonic()-start
observed['work_budget']=budget
(here/'observed.json').write_text(json.dumps(observed))
"""


@pytest.mark.parametrize("case,expected", [
    pytest.param("success", "accepted", id="J01-J06-nested-success"),
    pytest.param("partial", "refused", id="J02-partial-suspended-worker"),
    pytest.param("incompatible", "refused", id="J02-incompatible-job"),
    pytest.param("pipes", "refused", id="J03-inherited-pipes"),
    pytest.param("no-pipes", "refused", id="J03-independent-pipes"),
    pytest.param("hung", "DEADLINE_EXCEEDED", id="J04-image-deadline"),
    pytest.param("overall", "DEADLINE_EXCEEDED", id="J04-overall-deadline"),
    pytest.param("blocked-write", "CANCELLED", id="J04-blocked-raster"),
    pytest.param("crash-tree", "refused", id="J05-crash-tree"),
    pytest.param("bad-exit", "refused", id="J05-output-before-crash"),
    pytest.param("last-close", "last-close", id="J06-only-handle"),
])
def test_generated_job_tree(tmp_path, case, expected):
    import ctypes
    import os
    import sys
    from time import sleep

    (tmp_path / "tree.py").write_text(_TREE_FIXTURE, encoding="utf-8")
    watchdog = ocr._BatchJob()
    handles = []
    clean = False
    try:
        watchdog.configure()
        if case == "incompatible":
            # Its one active slot is occupied by the disposable supervisor.
            limits = ocr._ExtendedLimits()
            limits.basic.flags = 0x2000 | 0x8
            limits.basic.active_limit = 1
            assert watchdog.win.SetInformationJobObject(watchdog.job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
        env = {k: os.environ[k] for k in os.environ if k.upper() != "PANTRYPROOF_RECEIPT_TOKEN"}
        watchdog.create([sys._base_executable, "-I", "-B", "-c", _SUPERVISOR_FIXTURE,
                         *map(str, ocr._ENGINE_PATHS), case], env, str(tmp_path))
        watchdog.verify(sys._base_executable)
        watchdog.resume()
        end = monotonic() + 30
        while not watchdog.exited():
            if case == "last-close" and not handles and (tmp_path / "members.json").is_file():
                raw = (tmp_path / "members.json").read_text()
                if raw:
                    for pid in json.loads(raw).values():
                        handle = watchdog.api.OpenProcess(0x100000, False, pid)
                        handles.append(handle)
                        assert watchdog.api.WaitForSingleObject(handle, 0) == 258
                    (tmp_path / "observer-ready").touch()
            assert monotonic() < end, "Independent fixture watchdog expired"
            sleep(.01)
        assert watchdog.api.GetExitCodeProcess(watchdog.pi.process) == 0
        if case == "last-close":
            assert len(handles) >= 3
            assert all(watchdog.api.WaitForSingleObject(h, 3000) == 0 for h in handles)
        while watchdog.active():
            assert monotonic() < end, "Residual identified fixture process"
            sleep(.005)
        clean = True
    finally:
        for handle in handles:
            watchdog.api.CloseHandle(handle)
        watchdog.finish(not clean, [], monotonic() + 3)
    record = json.loads((tmp_path / "observed.json").read_bytes())
    assert record["supervisor_outside"] and record["limits_read_back"]
    assert record["create_attempts"] == 1
    if case == "incompatible":
        assert "root_pid" not in record and not (tmp_path / "root").exists()
    elif case == "partial":
        assert record["verified_suspended"] and "resume_count_one" not in record and not (tmp_path / "root").exists()
    else:
        assert record["verified_suspended"] and record["resume_count_one"]
    if case in ("last-close", "pipes", "no-pipes", "crash-tree"):
        assert {"child", "grandchild"} <= record["tree"].keys()
        assert record["breakaway"] in ("denied", "contained")
    if case != "last-close":
        assert record["result"] == expected
        assert record["finished"] and record["pipes_closed"] and record["io_stopped"]
        assert record["last_active"] == 0 and record["elapsed"] < 15
        if case != "incompatible":
            assert record["root_exit_verified"]


@pytest.mark.parametrize("stage", ["configure", "create", "verify", "resume", "cancel-before-resume"])
def test_J02_J04_startup_order_and_no_input(monkeypatch, tmp_path, stage):
    from types import SimpleNamespace

    events = []
    cancel = Event()
    class Fault:
        def step(self, name):
            events.append(name)
            if name == stage:
                raise OSError
        def configure(self): self.step("configure")
        def create(self, *args): self.step("create")
        def verify(self, exe):
            self.step("verify")
            if stage == "cancel-before-resume":
                cancel.set()
        def resume(self): self.step("resume")
        def finish(self, failed, threads, deadline):
            assert failed and not threads
            events.append("teardown")
    monkeypatch.setattr(ocr, "_BatchJob", Fault)
    ctx = receipt.LocalImageProcessingContextV0(monotonic() + 60, cancel)
    with pytest.raises((OSError, receipt.LocalImageProcessingRefusal)):
        ocr._batch_run(["generated.exe"], {}, str(tmp_path), SimpleNamespace(), ctx)
    stages = ["configure", "create", "verify", "resume"]
    last = "verify" if stage == "cancel-before-resume" else stage
    assert events == stages[:stages.index(last) + 1] + ["teardown"]


@pytest.mark.parametrize("fault", ["persistent-active", "root-live", "wait", "query", "terminate",
                                   "join", "pipe-close", "handle-close", "no-notification"])
def test_J07_J08_teardown_proof(monkeypatch, fault):
    from types import SimpleNamespace
    def fail():
        raise OSError
    job = ocr._BatchJob()
    closed = []
    job.job = 101
    job.pi.process, job.pi.thread = 102, 103
    def close(handle):
        closed.append(handle)
        if fault == "handle-close" and handle == 103: fail()
    monkeypatch.setattr(job, "api", SimpleNamespace(CloseHandle=close))
    monkeypatch.setattr(job, "terminate", fail if fault == "terminate" else lambda: None)
    monkeypatch.setattr(job, "active", fail if fault == "query" else lambda: int(fault == "persistent-active"))
    monkeypatch.setattr(job, "exited", fail if fault == "wait" else lambda: fault != "root-live")
    class Pipe:
        closed = False
        def close(self):
            if fault == "pipe-close": fail()
            self.closed = True
    class IO:
        ident = 1
        def join(self, timeout):
            if fault == "join": raise RuntimeError
        def is_alive(self): return False
    job.parent_pipes = [Pipe()]
    if fault == "no-notification":
        job.finish(False, [IO()], monotonic())
    else:
        with pytest.raises(receipt.LocalImageProcessingRefusal, match="^NATIVE_TEARDOWN_UNCONFIRMED$"):
            job.finish(True, [IO()], monotonic())
    assert closed == [103, 102, 101]


@pytest.mark.parametrize("fault", ["scratch", "late-cancel", "uncertain", "clean"])
def test_J05_J08_release_after_cleanup(tmp_path, monkeypatch, fault):
    from pathlib import Path

    provider = ocr.SubprocessOcrProvider("config", "det", "rec", batch_job=True, scratch_dir=tmp_path)
    cancel = Event()
    request = receipt.LocalImageOcrRequestV0(LocalImagePresentationContextV0("req-a", "img-a", "rct-a", "test"),
            "image/png", _GENERATED_PNG, sha256(_GENERATED_PNG).hexdigest(), "gat-a")
    def fake(frame, _, directory):
        (Path(directory) / "generated").touch()
        if fault == "uncertain":
            raise receipt.LocalImageProcessingRefusal("NATIVE_TEARDOWN_UNCONFIRMED")
        return dict(bgr8_sha256=frame.binding.bgr8_sha256, payload=dict(rec_texts=[], rec_scores=[], rec_polys=[]))
    def diagnose(stage, **details):
        if fault == "late-cancel" and stage == "PARENT_RESULT_VALIDATED":
            cancel.set()
    monkeypatch.setattr(provider, "_run", fake)
    monkeypatch.setattr(provider, "_diagnose", diagnose)
    if fault == "scratch":
        def refuse(*_):
            raise OSError
        monkeypatch.setattr(ocr.shutil, "rmtree", refuse)
    ctx = receipt.LocalImageProcessingContextV0(monotonic() + 60, cancel)
    if fault == "clean":
        assert provider(request, ctx).payload["rec_texts"] == ()
    else:
        expected = "CANCELLED" if fault == "late-cancel" else "NATIVE_TEARDOWN_UNCONFIRMED"
        with pytest.raises(receipt.LocalImageProcessingRefusal, match=f"^{expected}$"):
            provider(request, ctx)
    assert bool(list(tmp_path.iterdir())) == provider._quarantined == (fault in ("scratch", "uncertain"))


@pytest.mark.parametrize("count", [0, 2, 0xffffffff])
def test_J02_unexpected_previous_suspend_count(count):
    from types import SimpleNamespace
    job = ocr._BatchJob()
    job.win = SimpleNamespace(ResumeThread=lambda _: count)
    with pytest.raises(OSError):
        job.resume()


def test_J01_mocked_input_follows_verified_resume(monkeypatch, tmp_path):
    from io import BytesIO
    from types import SimpleNamespace

    events = []
    def event(label):
        events.append(label)
    class Writer(BytesIO):
        def write(self, raw):
            assert "resumed" in events
            event("input")
            return super().write(raw)
    class Job:
        def __init__(self):
            self.parent_pipes = [Writer(), BytesIO(b"{}")]
            self.pi = SimpleNamespace(process=1)
            self.api = SimpleNamespace(GetExitCodeProcess=lambda process: 0)
        def configure(self): event("configured")
        def create(self, *args): event("registered")
        def verify(self, exe): event("verified")
        def resume(self): event("resumed")
        def exited(self): return True
        def normal_drain(self): return True
        def finish(self, failed, threads, deadline):
            assert not failed and not any(t.is_alive() for t in threads)
            assert all(p.closed for p in self.parent_pipes)
            event("finished")
    monkeypatch.setattr(ocr, "_BatchJob", Job)
    frame = SimpleNamespace(binding=SimpleNamespace(width=1, height=1, bgr8_sha256="0"*64), packed_bgr8=b"abc")
    ctx = receipt.LocalImageProcessingContextV0(monotonic()+60, Event())
    assert ocr._batch_run(["fixture"], {}, str(tmp_path), frame, ctx) == {}
    assert events == ["configured","registered","verified","resumed","input","input","finished"]


def test_J01_root_signals_before_kernel_retires_its_only_process(monkeypatch):
    from types import SimpleNamespace
    job = ocr._BatchJob()
    counts = iter([SimpleNamespace(total=1, active=1), SimpleNamespace(total=1, active=0),
                   SimpleNamespace(total=2, active=1)])
    monkeypatch.setattr(job, "accounting", lambda: next(counts))
    assert job.normal_drain() is False
    assert job.normal_drain() is True
    with pytest.raises(OSError):
        job.normal_drain()

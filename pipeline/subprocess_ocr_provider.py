"""Local PaddleOCR via an ordinary Python subprocess and in-memory receipt I/O."""
import ctypes
from ctypes import wintypes as wt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory, mkdtemp
from threading import Event, Lock, Thread
from time import monotonic, perf_counter, sleep
from traceback import walk_tb

from pipeline.backend_local_image_receipt_v0 import (
    LocalImageProcessingRefusal, RetainedLocalImageRecognitionV0, _checkpoint, _snapshot_payload,
)
from pipeline.gate_c_live_source_gate_v0 import MAX_REGIONS, check_image_dimensions_v0
from pipeline.native_local_image_provider_v0 import _prepare_frame


_ROOT = Path(__file__).resolve().parents[1]
_ENGINE_PATHS = (
    _ROOT,
    Path(sys.executable).parent.parent / "Lib/site-packages",
)
_HEADER = struct.Struct(">II32s")
_OUTPUT_LIMIT = 512 * 1024
_DIAGNOSTIC_LIMIT = 4096
_TRACE_LIMIT = 16 * 1024
_STDERR_LIMIT = 8 * 1024
_L05_IMAGE_DIGEST = "4bb6cdd2b0bbc7e0652d622ed0a5959c2fca05155444358af5ec8596f376578e"
_BOOT = "import sys; sys.path[:0]=sys.argv[1:3]; from pipeline.subprocess_ocr_provider import worker; worker(*sys.argv[3:])"
_FONT_CACHE_BOOT = "import sys; sys.path.insert(0, sys.argv[1]); import matplotlib.font_manager"
_FONT_CACHE_NAME = re.compile(r"fontlist-v[0-9]+\.json")

# Process stderr in memory. Persist only fixed labels for known diagnostics.
_STDERR_MARKERS = {
    b"traceback (most recent call last)": "PYTHON_TRACEBACK",
    b"modulenotfounderror:": "MODULE_NOT_FOUND",
    b"dll load failed": "DLL_LOAD_FAILED",
    b"fatal python error": "PYTHON_FATAL_ERROR",
    b"access violation": "ACCESS_VIOLATION",
    b"out of memory": "OUT_OF_MEMORY",
    b"illegal instruction": "ILLEGAL_INSTRUCTION",
    b"segmentation fault": "SEGMENTATION_FAULT",
}


def _exception_details(exc):
    # Omit exception messages, source lines, absolute paths and locals. They can
    # contain input data or environment values, including in third-party code.
    def label(value):
        return value if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.<>-]{0,63}", value) else "<unknown>"

    frames = [(label(Path(frame.f_code.co_filename).name), line, label(frame.f_code.co_name))
              for frame, line in walk_tb(exc.__traceback__)]
    details = {"category": label(type(exc).__name__), "traceback": frames[-12:]}
    if isinstance(exc, OSError):
        for key in ("errno", "winerror"):
            value = getattr(exc, key, None)
            if type(value) is int:
                details[key] = value
    return details


class _RequestTrace:
    def __init__(self, directory):
        self.stream = None
        self.used = 0
        if directory is not None:
            try:
                self.stream = NamedTemporaryFile(mode="wb", prefix="ocr-worker-", suffix=".jsonl",
                                                 dir=directory, delete=False)
            except OSError:
                print("LOCAL_OCR_DIAGNOSTIC_UNAVAILABLE", file=sys.stderr)

    def record(self, stage, **details):
        if self.stream is None:
            return
        line = (json.dumps({"stage": stage, **details}, ensure_ascii=True) + "\n").encode("ascii")
        if self.used + len(line) > _TRACE_LIMIT:
            line = b'{"stage":"DIAGNOSTIC_LIMIT_REACHED"}\n'
            if self.used + len(line) > _TRACE_LIMIT:
                return
        try:
            self.stream.write(line)
            self.used += len(line)
            self.stream.flush()
        except OSError:
            self.close()
            print("LOCAL_OCR_DIAGNOSTIC_UNAVAILABLE", file=sys.stderr)

    def close(self):
        if self.stream is not None:
            try:
                self.stream.close()
            except OSError:
                pass
            self.stream = None


def recognition_payload(result, width, height):
    """Project PaddleX recognition fields and ignore unrelated result metadata."""
    from types import SimpleNamespace

    if not isinstance(result, dict) or "error" in result:
        raise ValueError("Unexpected PaddleOCR result")
    texts, scores, polygons = (result[k] for k in ("rec_texts", "rec_scores", "rec_polys"))
    if not all(type(values) is list for values in (texts, scores, polygons)) or not (
        len(texts) == len(scores) == len(polygons) <= MAX_REGIONS
    ):
        raise ValueError("Invalid recognition arrays")
    geometry = []
    for polygon in polygons:
        if hasattr(polygon, "tolist"):
            if polygon.ndim != 2 or polygon.shape[1] != 2 or not 3 <= polygon.shape[0] <= 8:
                raise ValueError("Invalid recognition polygon")
            polygon = polygon.tolist()
        geometry.append(polygon)
    payload = dict(rec_texts=texts, rec_scores=scores, rec_polys=geometry)
    normalized = _snapshot_payload(SimpleNamespace(payload=payload, width=width, height=height))
    if any(not polygon for polygon in normalized["rec_polys"]):
        raise ValueError("Missing recognition polygon")
    return normalized


def worker(configuration, detector, recognizer, scratch, diagnostic_mode=""):
    if diagnostic_mode not in ("l05", "session"):
        _recognize(configuration, detector, recognizer, scratch, lambda *_, **_details: None)
        return
    capture_stderr = diagnostic_mode == "session"
    with (Path(scratch) / "ocr-diagnostic.jsonl").open("x", encoding="ascii") as stream:
        stage = "WORKER_STARTUP"

        def record(name, **details):
            nonlocal stage
            if name != "ENGINE_CLOSED":
                stage = name
            stream.write(json.dumps({"stage": name, **details}, ensure_ascii=True) + "\n")
            stream.flush()

        try:
            record(stage)
            _recognize(configuration, detector, recognizer, scratch, record, capture_stderr=capture_stderr)
        except BaseException as exc:
            details = _exception_details(exc) if capture_stderr else {"category": type(exc).__name__}
            record("WORKER_EXCEPTION", operation=stage, **details)
            raise


def _recognize(configuration, detector, recognizer, scratch, record, *, capture_stderr=False):
    from scripts import synthetic_receipt_backend_smoke_v0 as l05

    if capture_stderr:
        record("RASTER_READ")
    width, height, digest = _HEADER.unpack(sys.stdin.buffer.read(_HEADER.size))
    check_image_dimensions_v0(width, height)
    size = width * height * 3
    raster = sys.stdin.buffer.read(size + 1)
    if len(raster) != size or hashlib.sha256(raster).digest() != digest:
        raise ValueError("Invalid input raster")
    if capture_stderr:
        record("OFFLINE_SCOPE_SETUP")
    with l05._offline_scope(Path(scratch)), l05._quiet(keep_stderr=capture_stderr):
        record("MODEL_INITIALIZATION")
        started = perf_counter()
        with l05._optional_ccache_probe():
            import numpy as np
            from paddleocr import PaddleOCR
            from paddlex.inference.utils.official_models import official_models

            l05._resolver_restore = (official_models, official_models.get_model_path)
            official_models.get_model_path = l05._deny
            engine = PaddleOCR(
                paddlex_config=configuration,
                text_detection_model_name="PP-OCRv6_medium_det", text_detection_model_dir=detector,
                text_recognition_model_name="PP-OCRv6_medium_rec", text_recognition_model_dir=recognizer,
                device="cpu", cpu_threads=2, enable_mkldnn=False, use_doc_orientation_classify=False,
                use_doc_unwarping=False, use_textline_orientation=False, return_word_box=False,
            )
        record("MODEL_INITIALIZED", seconds=perf_counter() - started)
        results = None
        try:
            array = np.ndarray((height, width, 3), dtype=np.uint8, buffer=raster)
            record("OCR_INFERENCE")
            started = perf_counter()
            results = engine.predict_iter(array)
            result = next(results)
            if next(results, None) is not None:
                raise ValueError("Expected one receipt result")
            record("OCR_INFERRED", seconds=perf_counter() - started)
            record("RESULT_VALIDATION")
            if result["doc_preprocessor_res"]["output_img"] is not array:
                raise ValueError("Receipt or coordinate association refused")
            if hashlib.sha256(raster).digest() != digest:
                raise ValueError("Receipt raster changed")
            payload = recognition_payload(result, width, height)
            if capture_stderr:
                record("RESULT_NORMALIZED")
        finally:
            try:
                try:
                    if results is not None:
                        results.close()
                finally:
                    engine.close()
            except Exception:
                record("ENGINE_CLEANUP_FAILED")
                raise
            record("ENGINE_CLOSED")
        if l05._guard_failure:
            record("LOCAL_OCR_GUARD")
            raise ValueError("Local OCR guard refused")
    record("RESULT_SERIALIZATION")
    raw = json.dumps({"bgr8_sha256": digest.hex(), "payload": payload}, ensure_ascii=False, allow_nan=False)
    sys.stdout.buffer.write(raw.encode("utf-8"))
    if capture_stderr:
        sys.stdout.buffer.flush()
        record("RESULT_EMITTED")



# These Win32 layouts mirror the native host. The conventional worker must
# allow ordinary descendants and inherits only its three standard handles.
class _BasicLimits(ctypes.Structure):
    _fields_ = [("process_time", wt.LARGE_INTEGER), ("job_time", wt.LARGE_INTEGER),
                ("flags", wt.DWORD), ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t),
                ("active_limit", wt.DWORD), ("affinity", ctypes.c_size_t),
                ("priority", wt.DWORD), ("scheduling", wt.DWORD)]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [("basic", _BasicLimits), ("io", wt.LARGE_INTEGER * 6),
                ("memory", ctypes.c_size_t * 4)]


class _Accounting(ctypes.Structure):
    _fields_ = [("times", wt.LARGE_INTEGER * 4), ("faults", wt.DWORD),
                ("total", wt.DWORD), ("active", wt.DWORD), ("terminated", wt.DWORD)]


class _Startup(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("reserved", wt.LPWSTR), ("desktop", wt.LPWSTR),
                ("title", wt.LPWSTR), ("geometry", wt.DWORD * 7), ("flags", wt.DWORD),
                ("show", wt.WORD), ("reserved_size", wt.WORD), ("reserved_bytes", wt.LPVOID),
                ("stdin", wt.HANDLE), ("stdout", wt.HANDLE), ("stderr", wt.HANDLE),
                ("attributes", wt.LPVOID)]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [("process", wt.HANDLE), ("thread", wt.HANDLE),
                ("pid", wt.DWORD), ("tid", wt.DWORD)]


def _kernel():
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    h, p, d, b, n = wt.HANDLE, wt.LPVOID, wt.DWORD, wt.BOOL, ctypes.c_size_t
    signatures = {
        "CreateJobObjectW": (h, p, wt.LPCWSTR),
        "SetInformationJobObject": (b, h, d, p, d),
        "QueryInformationJobObject": (b, h, d, p, d, p),
        "IsProcessInJob": (b, h, h, p),
        "InitializeProcThreadAttributeList": (b, p, d, d, p),
        "UpdateProcThreadAttribute": (b, p, d, n, p, n, p, p),
        "DeleteProcThreadAttributeList": (None, p),
        "CreateProcessW": (b, wt.LPCWSTR, wt.LPWSTR, p, p, b, d, p, wt.LPCWSTR, p, p),
        "QueryFullProcessImageNameW": (b, h, d, wt.LPWSTR, p),
        "ResumeThread": (d, h),
        "TerminateJobObject": (b, h, wt.UINT),
    }
    for name, (result, *args) in signatures.items():
        function = getattr(dll, name)
        function.restype, function.argtypes = result, args
    return dll


def _checked(success):
    if not success:
        raise OSError("Batch worker control failed")


class _BatchJob:
    def __init__(self):
        import _winapi
        self.api = _winapi
        self.win = _kernel()
        self.job = None
        self.pi = _ProcessInfo()
        self.membership_verified = False
        self.parent_pipes = []
        self.child_fds = []

    def member(self, process):
        result = wt.BOOL()
        _checked(self.win.IsProcessInJob(process, self.job, ctypes.byref(result)))
        return bool(result.value)

    def accounting(self):
        counts = _Accounting()
        _checked(self.win.QueryInformationJobObject(self.job, 1, ctypes.byref(counts),
                                                    ctypes.sizeof(counts), None))
        return counts

    def active(self):
        return self.accounting().active

    def normal_drain(self):
        counts = self.accounting()
        if counts.active == 0:
            return True
        # The root handle can signal just before the job retires its count.
        # Only a one-process lifetime proves the pending count is that root.
        _checked(counts.total == 1 and counts.active == 1)
        return False

    def configure(self):
        self.job = self.win.CreateJobObjectW(None, None)
        _checked(self.job)
        limits = _ExtendedLimits()
        limits.basic.flags = 0x2000  # KILL_ON_JOB_CLOSE, neither breakaway flag
        _checked(self.win.SetInformationJobObject(self.job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        actual = _ExtendedLimits()
        _checked(self.win.QueryInformationJobObject(self.job, 9, ctypes.byref(actual), ctypes.sizeof(actual), None))
        _checked(actual.basic.flags == limits.basic.flags and not os.get_handle_inheritable(self.job))
        _checked(not self.member(self.api.GetCurrentProcess()))

    def _stdio(self):
        import msvcrt
        for mode in ("wb", "rb"):
            read_fd, write_fd = os.pipe()
            parent, child = (write_fd, read_fd) if mode == "wb" else (read_fd, write_fd)
            self.child_fds.append(child)
            try:
                self.parent_pipes.append(os.fdopen(parent, mode))
            except BaseException:
                os.close(parent)
                raise
        self.child_fds.append(os.open(os.devnull, os.O_WRONLY | os.O_BINARY))
        return (wt.HANDLE * 3)(*(msvcrt.get_osfhandle(fd) for fd in self.child_fds))

    def create(self, command, env, directory):
        handles = self._stdio()
        jobs = (wt.HANDLE * 1)(self.job)
        size = ctypes.c_size_t()
        self.win.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
        _checked(ctypes.get_last_error() == 122 and size.value)
        attributes = ctypes.create_string_buffer(size.value)
        _checked(self.win.InitializeProcThreadAttributeList(attributes, 2, 0, ctypes.byref(size)))
        try:
            for key, value in ((0x20002, handles), (0x2000D, jobs)):
                _checked(self.win.UpdateProcThreadAttribute(attributes, 0, key, ctypes.byref(value),
                                                            ctypes.sizeof(value), None, None))
            info = _Startup()
            info.size, info.flags = ctypes.sizeof(info), 0x100
            info.stdin, info.stdout, info.stderr = handles
            info.attributes = ctypes.addressof(attributes)
            environment = ctypes.create_unicode_buffer("\0".join(
                f"{k}={env[k]}" for k in sorted(env, key=str.upper)) + "\0")
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            # DETACHED_PROCESS avoids allocating a hidden console and associated
            # console host. The explicit standard handles still carry the raster.
            creation_flags = 0x00000008 | 0x00080000 | 0x00000400 | 0x00000004
            # Detached, extended startup info, Unicode environment, suspended.
            # CreateProcess writes directly into the owner's teardown registry.
            _checked(self.win.CreateProcessW(command[0], ctypes.create_unicode_buffer(subprocess.list2cmdline(command)),
                                             None, None, True, creation_flags, environment, directory,
                                             ctypes.byref(info), ctypes.byref(self.pi)))
        finally:
            self.win.DeleteProcThreadAttributeList(attributes)
        self.close_child_ends()

    def close_child_ends(self):
        while self.child_fds:
            os.close(self.child_fds[-1])
            self.child_fds.pop()

    def verify(self, executable):
        name = ctypes.create_unicode_buffer(32768)
        size = wt.DWORD(len(name))
        _checked(self.win.QueryFullProcessImageNameW(self.pi.process, 0, name, ctypes.byref(size)))
        _checked(os.path.samefile(name.value, executable) and self.member(self.pi.process))
        self.membership_verified = True

    def resume(self):
        _checked(self.win.ResumeThread(self.pi.thread) == 1)

    def exited(self):
        result = self.api.WaitForSingleObject(self.pi.process, 0)
        _checked(result in (0, 258))
        return result == 0

    def terminate(self):
        try:
            _checked(self.win.TerminateJobObject(self.job, 1))
        finally:
            if self.pi.process and not self.membership_verified and not self.exited():
                self.api.TerminateProcess(self.pi.process, 1)

    def finish(self, failed, threads, deadline):
        verified = True
        if self.job:
            try:
                if failed:
                    self.terminate()
            except OSError:
                verified = False
            try:
                while True:
                    if (not self.pi.process or self.exited()) and self.active() == 0:
                        break
                    if monotonic() >= deadline:
                        raise TimeoutError
                    sleep(0.005)
            except OSError:
                verified = False
        try:
            self.close_child_ends()
        except OSError:
            verified = False
        for thread in threads:
            if thread.ident is not None:
                try:
                    thread.join(max(0, deadline - monotonic()))
                except (RuntimeError, OSError):
                    verified = False
        # Closing a buffered stream in use may block taking its internal lock.
        if any(t.is_alive() for t in threads):
            verified = False
        else:
            for pipe in self.parent_pipes:
                try:
                    pipe.close()
                    verified &= pipe.closed
                except (OSError, ValueError):
                    verified = False
        for handle in (self.pi.thread, self.pi.process, self.job):
            if handle:
                try:
                    self.api.CloseHandle(handle)
                except OSError:
                    verified = False
        if not verified:
            raise LocalImageProcessingRefusal("NATIVE_TEARDOWN_UNCONFIRMED")


# The pinned prototype profile grants twenty seconds for teardown within the
# earlier batch/image deadline. No fresh timeout is issued during cleanup.
_BATCH_TEARDOWN_RESERVE = 20.0


def _batch_run(command, env, workspace, frame, context):
    cutoff = context.deadline - _BATCH_TEARDOWN_RESERVE

    def checkpoint():
        _checkpoint(context)
        if monotonic() >= cutoff:
            raise LocalImageProcessingRefusal("DEADLINE_EXCEEDED")

    checkpoint()
    job = _BatchJob()
    threads = []
    failed = Event()
    output = bytearray()

    def send():
        try:
            with job.parent_pipes[0] as pipe:
                b = frame.binding
                pipe.write(_HEADER.pack(b.width, b.height, bytes.fromhex(b.bgr8_sha256)))
                pipe.write(frame.packed_bgr8)
        except (OSError, ValueError):
            failed.set()

    def receive():
        try:
            with job.parent_pipes[1] as pipe:
                while chunk := pipe.read1(8192):
                    if len(output) + len(chunk) > _OUTPUT_LIMIT:
                        failed.set()
                        return
                    output.extend(chunk)
        except (OSError, ValueError):
            failed.set()

    accepted = False
    try:
        job.configure()
        checkpoint()
        job.create(command, env, workspace)
        job.verify(command[0])
        checkpoint()
        job.resume()
        checkpoint()
        threads.extend((Thread(target=send, daemon=True), Thread(target=receive, daemon=True)))
        for thread in threads:
            thread.start()
        while True:
            checkpoint()
            _checked(not failed.is_set())
            if job.exited():
                _checked(job.api.GetExitCodeProcess(job.pi.process) == 0)
                if job.normal_drain() and not any(t.is_alive() for t in threads):
                    break
            sleep(0.005)
        _checked(not failed.is_set())
        result = json.loads(output)
        checkpoint()
        accepted = True
        return result
    finally:
        job.finish(not accepted, threads, min(context.deadline, monotonic() + _BATCH_TEARDOWN_RESERVE))


def prepare_worker_font_cache() -> tuple[str, bytes] | None:
    """Build Matplotlib's font inventory before admitting application receipts."""
    try:
        with TemporaryDirectory(prefix="pantryproof-ocr-fonts-") as workspace:
            env = {key: value for key, value in os.environ.items()
                   if key.upper() != "PANTRYPROOF_RECEIPT_TOKEN"}
            env.update(MPLCONFIGDIR=workspace, TEMP=workspace, TMP=workspace)
            subprocess.run(
                [sys._base_executable, "-I", "-B", "-c", _FONT_CACHE_BOOT, str(_ENGINE_PATHS[1])],
                cwd=workspace, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=True, timeout=15,
            )
            candidates = [path for path in Path(workspace).iterdir() if _FONT_CACHE_NAME.fullmatch(path.name)]
            if len(candidates) == 1:
                cache = candidates[0]
                with cache.open("rb") as stream:
                    data = stream.read(_OUTPUT_LIMIT + 1)
                if 0 < len(data) <= _OUTPUT_LIMIT:
                    return cache.name, data
    except (OSError, subprocess.SubprocessError):
        pass
    return None


class SubprocessOcrProvider:
    def __init__(self, configuration, detector, recognizer, *, l05_diagnostics=None, diagnostics_dir=None,
                 scratch_dir=None, batch_job=False, worker_font_cache=None):
        self._batch_job = batch_job
        self._model_args = (str(configuration), str(detector), str(recognizer))
        self._active = Lock()
        self._quarantined = False
        self._l05_diagnostics = l05_diagnostics
        self._diagnostics_dir = diagnostics_dir
        self._scratch_dir = scratch_dir
        self._trace = None
        self._worker_font_cache = worker_font_cache

    def _diagnose(self, stage, **details):
        if self._l05_diagnostics is not None:
            self._l05_diagnostics.append({"stage": stage, **details})
        if self._trace is not None:
            self._trace.record(stage, **details)

    def __call__(self, request, context):
        _checkpoint(context)
        if not self._active.acquire(blocking=False):
            raise LocalImageProcessingRefusal("NATIVE_EXECUTOR_BUSY")
        try:
            self._trace = _RequestTrace(self._diagnostics_dir) if self._diagnostics_dir is not None else None
            if self._quarantined:
                raise LocalImageProcessingRefusal("PROCESSOR_UNAVAILABLE")
            self._diagnose("FRAME_PREPARATION")
            frame, _, _ = _prepare_frame(request, context)
            binding = frame.binding
            if self._scratch_dir is not None:
                self._diagnose("FRAME_BOUND", bgr8_sha256=binding.bgr8_sha256,
                               width=binding.width, height=binding.height)
            if self._l05_diagnostics is not None and binding.encoded_sha256 != _L05_IMAGE_DIGEST:
                raise ValueError("Diagnostic capture is restricted to the fixed L05 PNG")
            if self._batch_job:
                scratch_path = Path(mkdtemp(prefix="pantryproof-ocr-", dir=self._scratch_dir))
                try:
                    output = self._run(frame, context, str(scratch_path))
                except LocalImageProcessingRefusal as exc:
                    if exc.code == "NATIVE_TEARDOWN_UNCONFIRMED":
                        self._quarantined = True
                    raise
                finally:
                    if not self._quarantined:
                        try:
                            shutil.rmtree(scratch_path)
                            _checked(not scratch_path.exists())
                        except OSError:
                            self._quarantined = True
                            raise LocalImageProcessingRefusal("NATIVE_TEARDOWN_UNCONFIRMED") from None
            else:
                scratch = TemporaryDirectory(prefix="pantryproof-ocr-", dir=self._scratch_dir)
                try:
                    output = self._run(frame, context, scratch.name)
                finally:
                    try:
                        scratch.cleanup()
                    except OSError:
                        self._quarantined = True
                        raise LocalImageProcessingRefusal("NATIVE_TEARDOWN_UNCONFIRMED") from None
                    finally:
                        self._diagnose("SCRATCH_CLEANUP", absent=not Path(scratch.name).exists())
            self._diagnose("PARENT_RESULT_VALIDATION")
            if set(output) != {"bgr8_sha256", "payload"}:
                self._diagnose("UNEXPECTED_RESULT_FIELDS")
                raise LocalImageProcessingRefusal("OCR_SOURCE_BINDING_MISMATCH")
            if output["bgr8_sha256"] != binding.bgr8_sha256:
                self._diagnose("RASTER_DIGEST_MISMATCH")
                raise LocalImageProcessingRefusal("OCR_SOURCE_BINDING_MISMATCH")
            recognition = RetainedLocalImageRecognitionV0(
                request, binding.encoded_sha256, binding.width, binding.height, output["payload"],
            )
            payload = _snapshot_payload(recognition)
            self._diagnose("PARENT_RESULT_VALIDATED")
            if self._batch_job:
                _checkpoint(context)
            return RetainedLocalImageRecognitionV0(request, binding.encoded_sha256, binding.width, binding.height, payload)
        except LocalImageProcessingRefusal as exc:
            self._diagnose("PROVIDER_REFUSAL", category=type(exc).__name__, code=exc.code)
            raise
        except Exception as exc:
            details = _exception_details(exc) if self._trace is not None else {"category": type(exc).__name__}
            self._diagnose("PROVIDER_EXCEPTION", **details)
            raise LocalImageProcessingRefusal("OCR_ENGINE_FAILURE") from None
        finally:
            if self._trace is not None:
                self._trace.close()
                self._trace = None
            self._active.release()

    def _run(self, frame, context, workspace):
        _checkpoint(context)
        b = frame.binding
        # Start the base Python directly to avoid a separate Windows venv redirector process.
        command = [sys._base_executable, "-I", "-B", "-c", _BOOT,
                   *map(str, _ENGINE_PATHS), *self._model_args, workspace]
        if self._batch_job:
            env = {k: os.environ[k] for k in os.environ if k.upper() != "PANTRYPROOF_RECEIPT_TOKEN"}
            return _batch_run(command, env, workspace, frame, context)
        if self._worker_font_cache is not None:
            name, data = self._worker_font_cache
            directory = Path(workspace) / "mplconfigdir"
            cache = directory / name
            try:
                directory.mkdir()
                with cache.open("xb") as stream:
                    stream.write(data)
            except OSError:
                # A cache miss uses Matplotlib's normal discovery inside scratch.
                cache.unlink(missing_ok=True)
            _checkpoint(context)
        capture_stderr = self._trace is not None and self._trace.stream is not None
        if capture_stderr:
            command.append("session")
        elif self._l05_diagnostics is not None:
            command.append("l05")
        env = {key: value for key, value in os.environ.items() if key.upper() != "PANTRYPROOF_RECEIPT_TOKEN"}
        started = perf_counter()
        try:
            child = subprocess.Popen(
                command, cwd=workspace, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE if capture_stderr else subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            self._diagnose("WORKER_LAUNCH_FAILED", duration_seconds=round(perf_counter() - started, 6))
            raise
        self._diagnose("CHILD_STARTED")
        failed = Event()
        stdout = bytearray()
        stderr = bytearray()
        stderr_bytes = 0
        markers = set()

        def write_frame():
            try:
                with child.stdin:
                    child.stdin.write(_HEADER.pack(b.width, b.height, bytes.fromhex(b.bgr8_sha256)))
                    child.stdin.write(frame.packed_bgr8)
            except (OSError, ValueError):
                failed.set()

        def drain(pipe, buffer, limit, *, diagnostic=False):
            nonlocal stderr_bytes
            tail = b""
            try:
                with pipe:
                    while chunk := pipe.read1(8192):
                        available = limit - len(buffer)
                        if available:
                            buffer.extend(chunk[:available])
                        if diagnostic:
                            stderr_bytes += len(chunk)
                            searchable = tail + chunk.lower()
                            markers.update(label for marker, label in _STDERR_MARKERS.items() if marker in searchable)
                            tail = searchable[-64:]
            except (OSError, ValueError):
                if not diagnostic:
                    failed.set()

        threads = [Thread(target=write_frame, daemon=True),
                   Thread(target=drain, args=(child.stdout, stdout, _OUTPUT_LIMIT + 1), daemon=True)]
        if capture_stderr:
            threads.append(Thread(target=drain, args=(child.stderr, stderr, _STDERR_LIMIT),
                                  kwargs={"diagnostic": True}, daemon=True))
        try:
            for thread in threads:
                thread.start()
            while child.poll() is None or any(thread.is_alive() for thread in threads):
                _checkpoint(context)
                try:
                    child.wait(timeout=0.05)
                except subprocess.TimeoutExpired:
                    pass
                for thread in threads:
                    thread.join(timeout=0.01)
            _checkpoint(context)
            if child.returncode:
                self._diagnose("WORKER_NONZERO_EXIT")
                raise ValueError("Local OCR subprocess failed")
            if failed.is_set() or len(stdout) > _OUTPUT_LIMIT:
                self._diagnose("WORKER_IO_FAILURE" if failed.is_set() else "WORKER_STDOUT_LIMIT")
                raise ValueError("Local OCR subprocess failed")
            try:
                return json.loads(stdout)
            except (UnicodeError, ValueError):
                self._diagnose("WORKER_INVALID_JSON")
                raise
        except LocalImageProcessingRefusal as exc:
            self._diagnose("WORKER_INTERRUPTED", code=exc.code)
            raise
        finally:
            pipes = [child.stdin, child.stdout] + ([child.stderr] if capture_stderr else [])
            try:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=3)
                join_deadline = perf_counter() + 3
                for thread in threads:
                    if thread.ident is not None:
                        thread.join(timeout=max(0, join_deadline - perf_counter()))
                if any(thread.is_alive() for thread in threads):
                    raise TimeoutError("OCR pipe cleanup unconfirmed")
                for pipe in pipes:
                    pipe.close()
            except (OSError, subprocess.TimeoutExpired, TimeoutError):
                self._quarantined = True
                raise LocalImageProcessingRefusal("NATIVE_TEARDOWN_UNCONFIRMED") from None
            finally:
                details = dict(exit_code=child.poll(), pipes_closed=all(pipe.closed for pipe in pipes),
                               io_stopped=not any(thread.is_alive() for thread in threads))
                if capture_stderr:
                    details["duration_seconds"] = round(perf_counter() - started, 6)
                    self._trace.record("WORKER_STDERR", bytes_seen=stderr_bytes,
                                       truncated=stderr_bytes > _STDERR_LIMIT, markers=sorted(markers))
                    stderr.clear()
                self._diagnose("CHILD_CLEANUP", **details)
                if capture_stderr or self._l05_diagnostics is not None:
                    self._read_diagnostics(Path(workspace) / "ocr-diagnostic.jsonl")

    def _read_diagnostics(self, path):
        try:
            with path.open("rb") as stream:
                limit = _TRACE_LIMIT if self._trace is not None else _DIAGNOSTIC_LIMIT
                raw = stream.read(limit + 1)
            if len(raw) > limit:
                raise ValueError("Oversized diagnostic")
            for line in raw.splitlines(keepends=True):
                if not line.endswith(b"\n"):
                    raise ValueError("Incomplete worker diagnostic")
                event = json.loads(line)
                self._diagnose(event.pop("stage"), **event)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self._diagnose("CHILD_DIAGNOSTICS_UNAVAILABLE", category=type(exc).__name__)

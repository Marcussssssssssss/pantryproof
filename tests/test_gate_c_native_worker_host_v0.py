"""Deterministic host tests. These definitions never launch a worker or import OCR."""

from dataclasses import fields, replace
from hashlib import sha256
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from scripts import gate_c_native_worker_host_v0 as host
from scripts import gate_c_ocr_b2_probe_v0 as probe


def _case():
    root = Path.cwd() / "worker-host-test"
    image = b"x" * 80

    def pin(path):
        return probe.FilePin(str(path), 1, "1" * 64)

    def model(name):
        return tuple(pin(root / name / part) for part in ("inference.json", "inference.yml", "inference.pdiparams"))

    launch = host.LaunchSpec(str(root / "python.exe"), str(root), (str(root),), (("SystemRoot", str(root)),))
    profile = probe.NativeProfile(
        (pin(Path(launch.executable)), pin(Path(host.__file__).absolute())),
        model("PP-OCRv6_medium_det"), model("PP-OCRv6_medium_rec"), pin(root / "config"),
        pin(root / "controls"), 1, 100, 50, 1_000_000, str(root / "scratch"), 1_000,
        8192, 4096,
    )
    assets = (
        probe.Asset(probe.Witness.POSITIVE, len(image), sha256(image).hexdigest(), "2" * 64, "3" * 64),
        probe.Asset(probe.Witness.BLANK, 81, "9" * 64, "4" * 64, "5" * 64),
    )
    ticket = probe.Ticket("req-1", "img-2", "rct-3", "att-4")
    return launch, probe._Assignment(ticket, assets[0], assets, profile, 100, "gat-5"), image


def _policy():
    controls = Mock(spec=host.ProvisionedControls)
    evidence = host.IsolationEvidence(**{field.name: True for field in fields(host.IsolationEvidence)})
    controls.approve.return_value = True
    controls.before_launch.return_value = evidence
    controls.suspended_process.return_value = evidence
    controls.finish.return_value = host.FinalObservation(True, False)
    controls.violation_seen.return_value = False
    return controls


class WindowsHostTests(unittest.TestCase):
    def setUp(self):
        self.launch, self.assignment, self.image = _case()
        self.profile = self.assignment.profile
        self.assets = self.assignment.assets
        self.controls = _policy()
        self.host = host.WindowsWorkerHost(launch=self.launch, controls=self.controls)
        platform = patch.object(host.sys, "platform", "win32")
        clock = patch.object(host, "monotonic_ns", return_value=0)
        self.addCleanup(platform.stop)
        self.addCleanup(clock.stop)
        platform.start()
        clock.start()

    def _prepare(self):
        self.assertTrue(self.host.authorize(self.profile, self.assets))
        return self.host.prepare(self.profile, self.assignment.deadline)

    def _register(self, worker, win):
        worker._win = win
        worker._job = 90
        worker._process.handle = 60
        worker._process.thread = 70
        worker._process.pid = 80
        worker._job_assigned = True

    def test_unprovisioned_or_unapproved_host_refuses_without_opening_win32(self):
        with patch.object(host, "_Win32") as kernel:
            self.assertFalse(host.WindowsWorkerHost(launch=self.launch).authorize(self.profile, self.assets))
            self.controls.approve.return_value = 1
            self.assertFalse(self.host.authorize(self.profile, self.assets))
            with self.assertRaises(host.HostError):
                self.host.prepare(self.profile, 100)
            kernel.assert_not_called()

    def test_authorize_rejects_wrong_source_or_unpinned_executable(self):
        for pins in (self.profile.runtime[:1], self.profile.runtime[1:]):
            with self.subTest(pins=len(pins), pin=pins[0].path.endswith(".exe")):
                self.assertFalse(self.host.authorize(replace(self.profile, runtime=pins), self.assets))
        self.controls.approve.assert_not_called()

    def test_prepare_is_inert_exclusive_and_exact_profile(self):
        with patch.object(host, "_Win32") as kernel:
            self.assertTrue(self.host.authorize(self.profile, self.assets))
            with self.assertRaises(host.HostError):
                self.host.prepare(replace(self.profile), 100)
            worker = self.host.prepare(self.profile, 100)
            with self.assertRaises(host.HostError):
                self.host.prepare(self.profile, 100)
            self.assertFalse(self.host.authorize(self.profile, self.assets))
            self.assertTrue(worker.wait_exited(100))
            self.assertTrue(worker.cleanup(100))
            self.assertTrue(self.host.authorize(self.profile, self.assets))
            kernel.assert_not_called()

    def test_foreign_assignment_and_bootstrap_limit_refuse_before_launch(self):
        worker = self._prepare()
        with patch.object(host, "_Win32") as kernel:
            with self.assertRaises(host.HostError):
                worker.start(replace(self.assignment, profile=replace(self.profile)), self.image, 100)
            kernel.assert_not_called()
        self.controls.before_launch.assert_not_called()
        self.assertTrue(worker.wait_exited(100))
        self.assertTrue(worker.cleanup(100))
        worker = self._prepare()
        with patch.object(host, "_startup_frame", return_value=b"a" * (self.profile.ipc_bytes + 1)):
            with self.assertRaises(host.HostError):
                worker.start(self.assignment, self.image, 100)
        self.controls.before_launch.assert_not_called()

    def test_every_required_isolation_observation_is_checked_before_launch(self):
        evidence = self.controls.before_launch.return_value
        for field in fields(evidence):
            with self.subTest(control=field.name):
                self.host = host.WindowsWorkerHost(launch=self.launch, controls=self.controls)
                self.controls.before_launch.return_value = replace(evidence, **{field.name: False})
                worker = self._prepare()
                with patch.object(host, "_Win32") as kernel:
                    with self.assertRaisesRegex(host.HostError, "^Worker containment failed\\.$"):
                        worker.start(self.assignment, self.image, 100)
                    kernel.assert_not_called()
                self.assertTrue(worker.wait_exited(100))
                self.assertTrue(worker.cleanup(100))
                self.assertTrue(worker.isolation_failed())
                self.assertFalse(self.host.authorize(self.profile, self.assets))

    def test_wrong_suspended_process_never_resumes_and_remains_registered(self):
        worker = self._prepare()
        win = Mock()
        win.verify_process.side_effect = host.HostError("private path")
        with (patch.object(host, "_Win32", return_value=win), patch.object(host, "_verify_file"),
              patch.object(worker, "_open_job"), patch.object(worker, "_open_transport"),
              patch.object(worker, "_launch_suspended", side_effect=lambda: self._register(worker, win))):
            with self.assertRaisesRegex(host.HostError, "^Worker containment failed\\.$"):
                worker.start(self.assignment, self.image, 100)
        win.ResumeThread.assert_not_called()
        self.assertEqual(worker._registered_process(), host.RegisteredProcess(60, 80))
        win.TerminateJobObject.return_value = True
        worker.terminate(150)
        win.TerminateJobObject.assert_called_once_with(90, 1)
        self.controls.suspended_process.assert_not_called()

    def test_job_limit_readback_mismatch_stops_startup(self):
        worker = self._prepare()
        worker._win = Mock()
        worker._win.CreateJobObjectW.return_value = 90
        worker._win.SetInformationJobObject.return_value = True
        # The successful query leaves the returned limits empty.
        worker._win.QueryInformationJobObject.return_value = True
        with self.assertRaisesRegex(host.HostError, "limits unconfirmed"):
            worker._open_job()
        self.assertEqual(worker._job, 90)

    def test_cancellation_after_containment_verification_prevents_resume(self):
        worker = self._prepare()
        win = Mock()
        evidence = self.controls.before_launch.return_value

        def cancel(*_args):
            worker.interrupt()
            return evidence

        self.controls.suspended_process.side_effect = cancel
        with (patch.object(host, "_Win32", return_value=win), patch.object(host, "_verify_file"),
              patch.object(worker, "_open_job"), patch.object(worker, "_open_transport"),
              patch.object(worker, "_launch_suspended", side_effect=lambda: self._register(worker, win))):
            with self.assertRaises(InterruptedError):
                worker.start(self.assignment, self.image, 100)
        win.ResumeThread.assert_not_called()
        self.assertIsNotNone(worker._registered_process())

    def test_foreign_connected_pipe_stops_before_process_creation(self):
        worker = self._prepare()
        api = Mock(PIPE_ACCESS_DUPLEX=3, GENERIC_READ=4, GENERIC_WRITE=8, OPEN_EXISTING=3,
                   FILE_FLAG_OVERLAPPED=0x40000000)
        api.CreateFile.return_value = 21
        win = Mock(api=api)
        win.open_pipe.return_value = 20
        win.open_io_event.return_value = 22
        win.ConnectNamedPipe.return_value = False
        win.last_error.return_value = host._PIPE_CONNECTED
        win.pipe_pid.return_value = -1
        with (patch.object(host, "_Win32", return_value=win), patch.object(host, "_verify_file"),
              patch.object(worker, "_open_job"), patch.object(worker, "_launch_suspended") as launch):
            with self.assertRaises(host.HostError):
                worker.start(self.assignment, self.image, 100)
        launch.assert_not_called()
        self.assertTrue(worker.isolation_failed())

    def test_resume_order_and_bootstrap_then_original_image(self):
        worker = self._prepare()
        win = Mock()
        win.ResumeThread.return_value = 1
        worker._pipe = Mock()
        events = Mock()
        events.attach_mock(win.verify_process, "identity")
        events.attach_mock(win.require_job, "job")
        events.attach_mock(self.controls.suspended_process, "isolation")
        events.attach_mock(win.ResumeThread, "resume")
        events.attach_mock(worker._pipe.send, "send")
        with (patch.object(host, "_Win32", return_value=win), patch.object(host, "_verify_file"),
              patch.object(worker, "_open_job"), patch.object(worker, "_open_transport"),
              patch.object(worker, "_launch_suspended", side_effect=lambda: self._register(worker, win))):
            worker.start(self.assignment, self.image, 100)
        metadata = host._startup_frame(self.assignment, self.launch.import_paths)
        self.assertEqual(events.mock_calls, [
            call.identity(host.RegisteredProcess(60, 80), self.launch.executable), call.job(60, 90),
            call.isolation(host.RegisteredProcess(60, 80), self.profile, self.launch, 100),
            call.resume(70), call.send(metadata, 100), call.send(self.image, 100),
        ])
        self.assertIs(worker._pipe.send.call_args.args[0], self.image)
        restored = host._restore_assignment(json.loads(metadata))
        self.assertIs(restored.asset, restored.assets[0])
        self.assertEqual(restored.key(), self.assignment.key())

    def test_exit_is_handle_observed_and_isolation_veto_survives_cleanup_failure(self):
        worker = self._prepare()
        win = Mock()
        self._register(worker, win)
        worker._monitoring = True
        self.assertIsNone(worker.exit_code())
        win.api.WaitForSingleObject.return_value = 0
        win.api.GetExitCodeProcess.return_value = 7
        self.assertTrue(worker.wait_exited(100))
        win.api.GetExitCodeProcess.assert_called_once_with(60)
        self.assertEqual(worker.exit_code(), 7)
        self.controls.finish.return_value = host.FinalObservation(False, True)
        self.assertFalse(worker.cleanup(100))
        self.assertTrue(worker.isolation_failed())
        self.assertFalse(self.host.authorize(self.profile, self.assets))

    def test_no_exit_confirmation_retains_registration_and_quarantines(self):
        worker = self._prepare()
        win = Mock()
        self._register(worker, win)
        win.api.WaitForSingleObject.return_value = host._WAIT_TIMEOUT
        with patch.object(host, "monotonic_ns", return_value=150):
            self.assertFalse(worker.wait_exited(150))
        self.assertFalse(worker.cleanup(150))
        self.assertFalse(worker.isolation_failed())
        self.assertIsNotNone(worker._registered_process())
        self.assertFalse(self.host.authorize(self.profile, self.assets))

    def test_isolation_monitor_can_report_violation_even_without_exit(self):
        worker = self._prepare()
        self._register(worker, Mock())
        worker._monitoring = True
        self.controls.violation_seen.return_value = True
        self.assertFalse(worker.cleanup(100))
        self.assertTrue(worker.isolation_failed())
        self.controls.violation_seen.assert_called_once_with(self.profile)

    def test_termination_grace_waits_even_if_it_ends_before_original_deadline(self):
        worker = self._prepare()
        win = Mock()
        self._register(worker, win)
        win.TerminateJobObject.return_value = True
        win.api.WaitForSingleObject.side_effect = (host._WAIT_TIMEOUT, 0)
        win.api.GetExitCodeProcess.return_value = 1
        worker.terminate(90)
        self.assertTrue(worker.wait_exited(90))
        self.assertEqual(win.api.WaitForSingleObject.call_count, 2)
        self.assertEqual(worker.exit_code(), 1)


class FrameTests(unittest.TestCase):
    def setUp(self):
        self.pipe = host._Pipe(None, 88, 24, Event())

    def test_declared_oversize_is_refused_before_first_body_read(self):
        with patch.object(self.pipe, "_transfer", return_value=b"\x00\x00\x00\x19") as transfer:
            with self.assertRaises(host.HostError):
                self.pipe.receive(24, 100)
        transfer.assert_called_once_with(4, 100)

    def test_eof_is_only_valid_before_any_header_byte(self):
        with patch.object(self.pipe, "_transfer", return_value=None):
            self.assertIsNone(self.pipe.receive(24, 100))
        for reads in ((b"\x00", None), (b"\x00\x00\x00\x04", b"ab", None)):
            with self.subTest(reads=reads), patch.object(self.pipe, "_transfer", side_effect=reads):
                with self.assertRaisesRegex(host.HostError, "truncated"):
                    self.pipe.receive(24, 100)

    def test_partial_reads_and_writes_preserve_exact_frames(self):
        with patch.object(self.pipe, "_transfer", side_effect=(b"\x00", b"\x00\x00\x04", b"ab", b"cd")):
            self.assertEqual(self.pipe.receive(4, 100), b"abcd")
        with patch.object(self.pipe, "_transfer", side_effect=(2, 2, 1, 3)) as transfer:
            self.pipe.send(b"abcd", 100)
        self.assertEqual(transfer.call_args_list, [
            call(4, 100, b"\x00\x00\x00\x04"), call(2, 100, b"\x00\x04"),
            call(4, 100, b"abcd"), call(3, 100, b"bcd"),
        ])

    def test_interrupt_and_deadline_are_not_eof(self):
        with patch.object(host, "monotonic_ns", return_value=100):
            with self.assertRaises(TimeoutError):
                self.pipe.receive(24, 100)
        self.pipe.interrupted.set()
        with self.assertRaises(InterruptedError):
            self.pipe.receive(24, 100)

    def test_cancelled_io_keeps_buffer_and_pipe_until_completion_is_observed(self):
        win = SimpleNamespace(api=Mock())
        self.pipe.win = win
        pending = (host._Overlapped(), b"retained")
        self.pipe.pending = pending
        with (patch.object(self.pipe, "_cancel", return_value=True),
              patch.object(self.pipe, "_wait", side_effect=TimeoutError)):
            with self.assertRaises(TimeoutError):
                self.pipe.close(100)
        self.assertIs(self.pipe.pending, pending)
        self.assertEqual(self.pipe.handle, 88)
        win.api.CloseHandle.assert_not_called()

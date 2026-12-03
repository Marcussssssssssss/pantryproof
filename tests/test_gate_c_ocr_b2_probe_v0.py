"""Simulated P06 control-flow tests. This module supplies no native worker."""

from __future__ import annotations

import ast
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from itertools import count
from pathlib import Path
import struct
import unittest
from unittest.mock import patch
import zlib

from scripts import gate_c_ocr_b2_probe_v0 as probe


def _chunk(kind, payload):
    return (struct.pack(">I", len(payload)) + kind + payload +
            struct.pack(">I", zlib.crc32(kind + payload)))


@lru_cache(maxsize=2)
def _image_data(kind):
    # Tiny compressed test vectors with independently built RGB/BGR expectations.
    pixel = b"\x04\x17\x83" if kind is probe.Witness.POSITIVE else b"\xff\xff\xff"
    scanlines = (b"\x00" + pixel * 1100) * 700
    image = (b"\x89PNG\r\n\x1a\n" +
             _chunk(b"IHDR", struct.pack(">II5B", 1100, 700, 8, 2, 0, 0, 0)) +
             _chunk(b"IDAT", zlib.compress(scanlines)) + _chunk(b"IEND", b""))
    sha = lambda data: sha256(data).hexdigest()
    return image, probe.Asset(kind, len(image), sha(image),
                              sha(pixel * 770_000), sha(pixel[::-1] * 770_000))


def _configuration():
    # All identities here are deliberately simulated. No pin is opened.
    root = Path.cwd() / "p06-simulation"

    def pin(path):
        return probe.FilePin(str(root / path), 1, "1" * 64)

    def model(name):
        return tuple(pin(Path(name) / leaf)
                     for leaf in ("inference.json", "inference.pdiparams", "inference.yml"))

    return probe.NativeProfile(
        (pin("runtime"),), model("PP-OCRv6_medium_det"), model("PP-OCRv6_medium_rec"),
        pin("config"), pin("controls"), 1, 100, 20, 1000, str(root / "scratch"),
        500, 32768, 16384,
    )


def _assets():
    return tuple(_image_data(kind)[1] for kind in probe.Witness)


def _assignment(kind=probe.Witness.POSITIVE):
    assets = _assets()
    parts = tuple(f"{i:032x}" for i in range(1, 6))
    ticket = probe.Ticket(*(prefix + suffix for prefix, suffix in zip(
        ("req-", "img-", "rct-", "att-"), parts[:4])))
    return probe._Assignment(ticket, assets[0 if kind is probe.Witness.POSITIVE else 1],
                             assets, _configuration(), 100, "gat-" + parts[4])


class _Result(dict):
    pass


def _recognized(array=None, *, kind=probe.Witness.POSITIVE):
    texts, scores, polygons = (
        (["MILK 2 X 3.00 6.00", "TOTAL 6.00"], [0.875, None],
         [[(10, 10), (90, 10), (90, 30), (10, 30)],
          [(20, 40), (100, 40), (100, 60), (20, 60)]])
        if kind is probe.Witness.POSITIVE else ([], [], [])
    )
    return _Result(input_path=None, page_index=None, doc_preprocessor_res={"output_img": array},
                   model_settings={"use_doc_preprocessor": False, "use_textline_orientation": False},
                   return_word_box=False, rec_texts=texts, rec_scores=scores, rec_polys=polygons)


class _Iterator:
    def __init__(self, entries, fail_close=False):
        self.entries = iter(entries)
        self.fail_close = fail_close
        self.advances = self.closes = 0

    def __iter__(self):
        return self

    def __next__(self):
        self.advances += 1
        entry = next(self.entries)
        if isinstance(entry, Exception):
            raise entry
        return entry

    def close(self):
        self.closes += 1
        if self.fail_close:
            raise RuntimeError("private iterator error")


class _Provider:
    def __init__(self, results, *, fail_close=False, fail_iterator_close=False):
        self.results = results
        self.fail_close = fail_close
        self.fail_iterator_close = fail_iterator_close
        self.calls = self.closes = 0
        self.iterator = None
        self.array = None

    def predict_iter(self, array, **options):
        self.calls += 1
        self.array = array
        self.options = options
        self.iterator = _Iterator(self.results(array), self.fail_iterator_close)
        return self.iterator

    def close(self):
        self.closes += 1
        if self.fail_close:
            raise RuntimeError("private provider error")


class _Loopback:
    """Worker-side test channel. The supervisor protocol is tested separately."""
    def __init__(self, assignment, *, foreign_gate=False):
        self.assignment = assignment
        self.frames = []
        self.foreign_gate = foreign_gate

    def send(self, frame, _deadline):
        self.frames.append(frame)

    def receive(self, limit, _deadline):
        command = self.frames[-1][:1]
        body = b"" if command == b"D" else (
            b"gat-" + b"f" * 32 if self.foreign_gate else self.assignment.gate_id.encode("ascii"))
        reply = probe._frame(command, self.assignment, body)
        if len(reply) > limit:
            raise AssertionError("simulated frame exceeded bound")
        return reply

    def outcome(self):
        frame = self.frames[-1]
        return frame[:1], frame[1 + len(self.assignment.key()):]


class ProviderBoundaryTests(unittest.TestCase):
    def assert_refusal(self, reason, function, *args):
        with self.assertRaises(probe._Stop) as captured:
            function(*args)
        self.assertIs(captured.exception.reason, reason)

    def work(self, provider, *, kind=probe.Witness.POSITIVE, foreign_gate=False):
        import numpy as np

        attempt = _assignment(kind)
        channel = _Loopback(attempt, foreign_gate=foreign_gate)
        probe._work(attempt, _image_data(kind)[0], channel, np, lambda _profile: (provider, _Result))
        return channel

    def test_encoded_and_decoded_identity(self):
        png, pin = _image_data(probe.Witness.POSITIVE)
        self.assertEqual(len(probe._pixels(png, pin)), 2_310_000)
        for data, asset, reason in (
            (bytearray(png), pin, probe.Refusal.INPUT_INVALID),
            (png + b"x", pin, probe.Refusal.ENCODED_IDENTITY_MISMATCH),
            (png, replace(pin, encoded="0" * 64), probe.Refusal.ENCODED_IDENTITY_MISMATCH),
            (png, replace(pin, rgb="0" * 64), probe.Refusal.DECODED_IDENTITY_MISMATCH),
            (png, replace(pin, bgr="0" * 64), probe.Refusal.DECODED_IDENTITY_MISMATCH),
        ):
            with self.subTest(reason=reason):
                self.assert_refusal(reason, probe._pixels, data, asset)
        invalid = b"x" + png[1:]
        self.assert_refusal(probe.Refusal.PNG_REJECTED, probe._pixels, invalid,
                            replace(pin, encoded=sha256(invalid).hexdigest()))

    def test_array_and_association_checks(self):
        import numpy as np

        png, pin = _image_data(probe.Witness.POSITIVE)
        backing = probe._pixels(png, pin)
        array = np.ndarray((700, 1100, 3), dtype=np.uint8, buffer=backing)
        self.assertTrue(probe._array_ok(array, backing, pin.bgr, np))
        for bad in (array.copy(), array[:, ::-1], array[:, :, 0], array.view(np.int8)):
            self.assertFalse(probe._array_ok(bad, backing, pin.bgr, np))
        self.assertFalse(probe._array_ok(array, backing, "0" * 64, np))
        for changes in ({"doc_preprocessor_res": {"output_img": array.copy()}},
                        {"input_path": "simulated"}, {"page_index": 0},
                        {"model_settings": {"use_doc_preprocessor": True}}):
            with self.subTest(keys=tuple(changes)):
                self.assert_refusal(probe.Refusal.PROVIDER_IMAGE_MISMATCH,
                                    probe._association, _recognized(array) | changes, array)

    def test_one_record_and_normal_exhaustion(self):
        provider = _Provider(lambda array: [_recognized(array)])
        channel = self.work(provider)
        self.assertEqual(channel.outcome()[0], b"V")
        self.assertEqual([frame[:1] for frame in channel.frames], [b"D", b"G", b"V"])
        self.assertEqual((provider.calls, provider.iterator.advances, provider.iterator.closes,
                          provider.closes), (1, 2, 1, 1))
        self.assertFalse(provider.array.flags.writeable)
        self.assertEqual(provider.options, dict(use_doc_orientation_classify=False,
                                               use_doc_unwarping=False,
                                               use_textline_orientation=False, return_word_box=False))
        self.assertIs(type(probe._candidate(channel.outcome()[1], channel.assignment)), bytes)

    def test_iterator_failures_never_adapt_or_grant(self):
        cases = (
            (lambda _a: [], probe.Refusal.PROVIDER_RESULT_COUNT),
            (lambda a: [_recognized(a), _recognized(a)], probe.Refusal.PROVIDER_RESULT_COUNT),
            (lambda _a: [{"error": "private exception"}], probe.Refusal.PROVIDER_EXECUTION_FAILED),
            (lambda a: [_recognized(a), RuntimeError("private")], probe.Refusal.PROVIDER_EXECUTION_FAILED),
            (lambda _a: [object()], probe.Refusal.PROVIDER_RESULT_INVALID),
            (lambda a: [_recognized(a.copy())], probe.Refusal.PROVIDER_IMAGE_MISMATCH),
        )
        for results, reason in cases:
            with self.subTest(reason=reason), patch.object(probe.handoff, "adapt_paddleocr_result") as adapt:
                provider = _Provider(results)
                channel = self.work(provider)
                self.assertEqual(channel.outcome(), (b"R", reason.value.encode()))
                self.assertEqual([frame[:1] for frame in channel.frames], [b"D", b"R"])
                self.assertEqual(provider.iterator.closes, 1)
                adapt.assert_not_called()

    def test_recognition_bounds_and_original_values(self):
        import numpy as np

        good = _recognized()
        native_polygons = [np.array(polygon, dtype=np.int16) for polygon in good["rec_polys"]]
        converted = probe._recognition(good | {"rec_polys": native_polygons}, np)
        self.assertEqual(converted["rec_polys"], [polygon.tolist() for polygon in native_polygons])
        attempt = _assignment()
        channel = _Loopback(attempt)
        with patch.object(probe, "_verify_adapted_source", wraps=probe._verify_adapted_source) as verify:
            probe._compose(converted, attempt, channel)
        verify.assert_called_once()
        source = verify.call_args.args[0]
        self.assertEqual(tuple(token.raw_confidence for token in source.tokens), (0.875, None))
        self.assertEqual([token.original_text for token in source.tokens], good["rec_texts"])
        self.assertEqual(tuple((p.x, p.y) for p in source.tokens[0].polygon), tuple(good["rec_polys"][0]))
        self.assertEqual(probe._recognition(good | {"dt_polys": [[(0, 0)]]}, np)["rec_polys"],
                         good["rec_polys"])
        cases = (
            (good | {"partial": True}, probe.Refusal.PROVIDER_RESULT_INVALID),
            (good | {"rec_scores": [None]}, probe.Refusal.PROVIDER_RESULT_INVALID),
            (good | {"rec_scores": [True, None]}, probe.Refusal.PROVIDER_RESULT_INVALID),
            (good | {"rec_scores": [float("inf"), None]}, probe.Refusal.PROVIDER_RESULT_INVALID),
            (good | {"rec_texts": ["\ud800", "x"]}, probe.Refusal.PROVIDER_RESULT_INVALID),
            (good | {"rec_texts": ["x" * 257, "x"]}, probe.Refusal.PROVIDER_RESULT_LIMIT),
            (good | {"rec_texts": ["x"] * 129}, probe.Refusal.PROVIDER_RESULT_LIMIT),
            (good | {"rec_polys": [[(0, 0)] * 9, good["rec_polys"][1]]}, probe.Refusal.PROVIDER_RESULT_LIMIT),
            (good | {"rec_polys": [[(1101, 20)] * 3, good["rec_polys"][1]]},
             probe.Refusal.PROVIDER_RESULT_INVALID),
        )
        for record, reason in cases:
            with self.subTest(reason=reason):
                self.assert_refusal(reason, probe._recognition, record, np)
        del good["rec_polys"]
        good["dt_polys"] = []
        self.assert_refusal(probe.Refusal.PROVIDER_RESULT_INVALID, probe._recognition, good, np)

    def test_adapter_substitution_stops_before_gate(self):
        with patch.object(probe.handoff, "adapt_paddleocr_result", return_value=object()):
            channel = self.work(_Provider(lambda a: [_recognized(a)]))
        self.assertEqual(channel.outcome(), (b"R", b"ADAPTER_REFUSED"))
        self.assertEqual([frame[:1] for frame in channel.frames], [b"D", b"R"])

    def test_gate_grant_and_actual_p04_refusal(self):
        with patch.object(probe.handoff, "evaluate_gate_c_source_v0",
                          wraps=probe.handoff.evaluate_gate_c_source_v0) as evaluator:
            refused = self.work(_Provider(lambda a: [_recognized(a)]), foreign_gate=True)
            self.assertEqual(refused.outcome(), (b"R", b"GATE_RESERVATION_REFUSED"))
            evaluator.assert_not_called()
        def total_only(array):
            return _Result(_recognized(array) | {
                "rec_texts": ["TOTAL 6.00"], "rec_scores": [None],
                "rec_polys": [_recognized()["rec_polys"][1]],
            })
        channel = self.work(_Provider(lambda a: [total_only(a)]))
        self.assertEqual(channel.outcome(), (b"R", b"P04_REFUSED"))
        self.assertEqual([frame[:1] for frame in channel.frames], [b"D", b"G", b"R"])

    def test_equal_adapted_source_cannot_request_gate(self):
        import numpy as np

        attempt = _assignment()
        recognized = probe._recognition(_recognized(), np)
        channel = _Loopback(attempt)
        real_coordinator = probe.handoff.coordinate_synthetic_receipt_v0

        def substitute(**kw):
            kw["adapted_source"] = replace(kw["adapted_source"])
            return real_coordinator(**kw)

        with patch.object(probe.handoff, "coordinate_synthetic_receipt_v0", substitute):
            self.assert_refusal(probe.Refusal.GATE_RESERVATION_REFUSED,
                                probe._compose, recognized, attempt, channel)
        self.assertEqual(channel.frames, [])

    def test_blank_and_deferred_post_insufficient_error(self):
        def blank(array):
            return [_recognized(array, kind=probe.Witness.BLANK)]

        channel = self.work(_Provider(blank), kind=probe.Witness.BLANK)
        payload = probe._candidate(channel.outcome()[1], channel.assignment)
        self.assertIn(b"SOURCE_EVIDENCE_INSUFFICIENT", payload)

        def bad_projection(**_kwargs):
            raise RuntimeError("private presentation detail")

        with patch.object(probe.coordinator, "project_retained_b2_fixture_presentation_v1", bad_projection):
            channel = self.work(_Provider(blank), kind=probe.Witness.BLANK)
        self.assertEqual(channel.outcome(), (b"R", b"V1_REFUSED"))

    def test_unexpected_b2_result_refuses(self):
        def invalid_b2(_evidence):
            return object()

        with patch.object(probe.coordinator, "extract_b2", invalid_b2):
            channel = self.work(_Provider(lambda a: [_recognized(a)]))
        self.assertEqual(channel.outcome(), (b"R", b"B2_REFUSED"))

    def test_checked_recognition_is_composed_through_t03(self):
        def recognized(array):
            result = _recognized(array)
            result["rec_texts"] = ["RICE 2 X 4.50 9.00", "TOTAL 9.00"]
            return [result]

        with patch.object(probe.handoff, "process_generated_paddleocr_result_v0",
                          wraps=probe.handoff.process_generated_paddleocr_result_v0) as process:
            channel = self.work(_Provider(recognized))
        process.assert_called_once()
        self.assertEqual([frame[:1] for frame in channel.frames], [b"D", b"G", b"V"])
        payload = probe._candidate(channel.outcome()[1], channel.assignment)
        ticket = channel.assignment.ticket
        dto = probe.decode_and_validate_presentation_v1(
            payload, expected_request_id=ticket.request_id,
            expected_image_id=ticket.image_id, consumer_mode="FIXTURE",
        )
        self.assertEqual(dto.receipt.item_rows[0].fields[0].original_automatic_value, "RICE")
        self.assertEqual(dto.receipt.receipt_fields[2].original_automatic_value, "9.00")
        self.assertEqual(dto.automatic_extraction.producer.producer_id, "GATE_C_P06_OCR_B2_V0")

    def test_detached_gate_evidence_cannot_publish(self):
        real_coordinator = probe.handoff.coordinate_synthetic_receipt_v0

        def substitute(**kwargs):
            result = real_coordinator(**kwargs)
            trace = replace(result.trace, gate_result=replace(result.trace.gate_result))
            return replace(result, trace=trace)

        with patch.object(probe.handoff, "coordinate_synthetic_receipt_v0", substitute):
            channel = self.work(_Provider(lambda array: [_recognized(array)]))
        self.assertEqual(channel.outcome(), (b"R", b"ATTACHMENT_REFUSED"))

    def test_both_close_failures_withhold_candidate(self):
        for flags in ({"fail_close": True}, {"fail_iterator_close": True}):
            with self.subTest(flags=flags):
                provider = _Provider(lambda a: [_recognized(a)], **flags)
                channel = self.work(provider)
                self.assertEqual(channel.outcome(), (b"R", b"CLEANUP_UNCONFIRMED"))
                self.assertEqual((provider.iterator.closes, provider.closes), (1, 1))



class _Clock:
    now = 0

    def __call__(self):
        return self.now


class _Worker:
    def __init__(self, host):
        self.host = host
        self.steps = iter(("dispatch", "gate", "result", "eof"))
        self.assignment = None
        self.sent = []
        self.operations = []

    def start(self, assignment, image_bytes, deadline):
        self.assignment, self.image_bytes = assignment, image_bytes
        self.operations.append(("start", deadline))

    def send(self, frame, _deadline):
        self.sent.append(frame)

    def receive(self, maximum, _deadline):
        step = next(self.steps)
        a = self.assignment
        self.operations.append(step)
        if step == "dispatch":
            self.host.at_step("dispatch", a)
            record = probe._frame(b"D", a)
        elif step == "gate":
            if self.host.extra_gate:
                self.steps = iter(("replay",))
            self.host.at_step("gate", a)
            record = probe._frame(b"G", a)
        elif step == "replay":
            record = probe._frame(b"G", a)
        elif step == "result":
            self.host.at_step("result", a)
            payload = self.host.candidate(a)
            record = probe._frame(b"V", a, payload)
            if self.host.foreign_frame:
                record = record[:1] + b"foreign" + record[8:]
        else:
            return None
        if len(record) > maximum:
            raise RuntimeError("test host refused oversized frame")
        return record

    def wait_exited(self, deadline):
        self.operations.append(("wait", deadline))
        self.host.at_step("wait", self.assignment)
        return self.host.exited

    def exit_code(self):
        return self.host.exit_status

    def interrupt(self):
        self.operations.append("interrupt")

    def terminate(self, deadline):
        self.operations.append(("terminate", deadline))

    def cleanup(self, deadline):
        self.operations.append(("cleanup", deadline))
        self.host.at_step("cleanup", self.assignment)
        return self.host.clean

    def isolation_failed(self):
        return self.host.isolation


class _Host:
    def __init__(self):
        self.workers = []
        self.exited = self.clean = self.approved = True
        self.foreign_frame = self.extra_gate = self.isolation = False
        self.exit_status = 0
        self.at_step = lambda _step, _a: None
        self.candidate = self._real_fixture_candidate

    def authorize(self, profile, assets):
        # Simulated only. A native host must verify authorized pins and hard
        # I/O bounds, isolation, custody and process controls independently.
        return self.approved

    def prepare(self, _profile, _deadline):
        worker = _Worker(self)
        self.workers.append(worker)
        return worker

    @staticmethod
    def _real_fixture_candidate(assignment):
        import numpy as np

        # Construct expected V1 independently of this simulated IPC transcript.
        recognized = probe._recognition(_recognized(kind=assignment.asset.witness), np)
        return probe._compose(recognized, assignment, _Loopback(assignment))


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.assets = _assets()
        self.host = _Host()
        self.clock = _Clock()
        sequence = count(1)
        self.supervisor = probe.Supervisor(
            _configuration(), self.assets, host=self.host, clock=self.clock,
            nonce=lambda _size: f"{next(sequence):032x}",
        )

    def first(self):
        return self.supervisor.issue(self.assets[0]), _image_data(probe.Witness.POSITIVE)[0]

    def test_native_profile_is_default_deny(self):
        self.assertIs(probe.Supervisor().run(None, b"").refusal, probe.Refusal.PROFILE_UNAPPROVED)
        incomplete = replace(_configuration(), runtime=())
        blocked = probe.Supervisor(incomplete, self.assets, host=self.host)
        self.assertIs(blocked.run(None, b"").refusal, probe.Refusal.PROFILE_UNAPPROVED)
        self.host.approved = False
        ticket, image = self.first()
        self.assertIs(self.supervisor.run(ticket, image).refusal, probe.Refusal.PROFILE_UNAPPROVED)
        self.assertEqual(self.host.workers, [])

    def test_native_imports_are_local_to_worker_functions(self):
        tree = ast.parse(Path(probe.__file__).read_text(encoding="utf-8"))
        guarded = {"paddleocr", "paddlex", "numpy"}
        native_imports = set()

        def imported(node):
            if isinstance(node, ast.Import):
                return {item.name.split(".")[0] for item in node.names}
            if isinstance(node, ast.ImportFrom) and node.module:
                return {node.module.split(".")[0]}
            return set()

        for statement in tree.body:
            modules = set().union(*(imported(node) for node in ast.walk(statement)))
            hits = modules & guarded
            if hits:
                self.assertIsInstance(statement, ast.FunctionDef)
                self.assertIn(statement.name, {"_open_native", "_native_worker"})
                native_imports.update(hits)
        self.assertEqual(native_imports, guarded)

    def test_copied_foreign_stale_and_cancelled_attempts(self):
        ticket, image = self.first()
        self.assertIs(self.supervisor.run(replace(ticket), image).refusal, probe.Refusal.ATTEMPT_FOREIGN)
        foreign = probe.Supervisor(_configuration(), self.assets, host=self.host)
        self.assertIs(foreign.run(ticket, image).refusal, probe.Refusal.ATTEMPT_FOREIGN)
        second = self.supervisor.issue(self.assets[1])
        self.assertIs(self.supervisor.run(ticket, image).refusal, probe.Refusal.ATTEMPT_STALE)
        self.assertTrue(self.supervisor.cancel(second))
        blank = _image_data(probe.Witness.BLANK)[0]
        self.assertIs(self.supervisor.run(second, blank).refusal, probe.Refusal.ATTEMPT_CANCELLED)
        self.assertIs(self.supervisor.run(second, blank).refusal, probe.Refusal.ATTEMPT_DUPLICATE)
        self.assertEqual(self.host.workers, [])

    def test_collision_and_slot_reuse(self):
        repeated = probe.Supervisor(_configuration(), self.assets, host=self.host, nonce=lambda _: "a" * 32)
        self.assertIs(repeated.issue(self.assets[0]).refusal, probe.Refusal.GATE_RESERVATION_REFUSED)
        self.first()
        self.assertIs(self.supervisor.issue(self.assets[0]).refusal, probe.Refusal.ATTEMPT_DUPLICATE)

    def test_repeated_gate_grant_is_refused(self):
        self.host.extra_gate = True
        ticket, image = self.first()
        result = self.supervisor.run(ticket, image)
        self.assertIs(result.refusal, probe.Refusal.GATE_RESERVATION_REFUSED)
        self.assertIsNone(result.payload)
        self.assertEqual([frame[:1] for frame in self.host.workers[0].sent], [b"D", b"G"])

    def test_worker_binding_rejects_foreign_frame(self):
        self.host.foreign_frame = True
        ticket, image = self.first()
        result = self.supervisor.run(ticket, image)
        self.assertIs(result.refusal, probe.Refusal.ATTEMPT_FOREIGN)
        self.assertIsNone(result.payload)

    def test_expiry_at_dispatch_deadline(self):
        self.host.at_step = lambda step, assignment: setattr(self.clock, "now", assignment.deadline)
        ticket, image = self.first()
        result = self.supervisor.run(ticket, image)
        self.assertIs(result.refusal, probe.Refusal.ATTEMPT_EXPIRED)
        self.assertEqual(self.host.workers[0].sent, [])

    def test_expiry_at_cleanup_prevents_publication(self):
        def advance(step, assignment):
            if step == "cleanup":
                self.clock.now = assignment.deadline

        self.host.at_step = advance
        ticket, image = self.first()
        result = self.supervisor.run(ticket, image)
        self.assertIs(result.refusal, probe.Refusal.ATTEMPT_EXPIRED)
        self.assertIsNone(result.payload)

    def test_cancellation_at_cleanup_prevents_publication(self):
        ticket, image = self.first()

        def cancel_at_cleanup(step, _assignment):
            if step == "cleanup":
                self.assertTrue(self.supervisor.cancel(ticket))

        self.host.at_step = cancel_at_cleanup
        result = self.supervisor.run(ticket, image)
        self.assertIs(result.refusal, probe.Refusal.ATTEMPT_CANCELLED)
        self.assertIsNone(result.payload)

    def test_candidate_is_held_through_cleanup_and_only_published_once(self):
        ticket, image = self.first()
        checked = []

        def observe(step, _assignment):
            if step == "cleanup":
                repeated = self.supervisor.run(ticket, image)
                checked.append(repeated.refusal)
                self.assertIsNone(repeated.payload)

        self.host.at_step = observe
        first = self.supervisor.run(ticket, image)
        self.assertIsNone(first.refusal)
        self.assertIn(b"RESULT_AVAILABLE", first.payload)
        self.assertEqual(checked, [probe.Refusal.ATTEMPT_DUPLICATE])
        self.assertIs(self.supervisor.run(ticket, image).refusal, probe.Refusal.ATTEMPT_DUPLICATE)
        self.assertEqual(len(self.host.workers), 1)

    def test_unconfirmed_exit_blocks_candidate_and_quarantines(self):
        self.host.exited = False
        ticket, image = self.first()
        result = self.supervisor.run(ticket, image)
        self.assertIs(result.refusal, probe.Refusal.CLEANUP_UNCONFIRMED)
        self.assertIsNone(result.payload)
        self.assertTrue(any(type(step) is tuple and step[0] == "terminate"
                            for step in self.host.workers[0].operations))
        self.assertIs(self.supervisor.issue(self.assets[1]).refusal, probe.Refusal.PROFILE_UNAPPROVED)

    def test_isolation_is_sticky_and_overrides_cleanup_failure(self):
        self.host.isolation, self.host.clean = True, False
        ticket, image = self.first()
        result = self.supervisor.run(ticket, image)
        self.assertIs(result.refusal, probe.Refusal.ISOLATION_VIOLATION)
        self.assertIsNone(result.payload)

    def test_caught_simulated_side_effects_still_veto_publication(self):
        for operation in ("file_write", "network", "subprocess"):
            with self.subTest(operation=operation):
                self.setUp()
                ticket, image = self.first()
                attempts = []

                def deny_effect(step, _assignment):
                    if step != "result":
                        return
                    try:
                        attempts.append(operation)
                        self.host.isolation = True
                        raise PermissionError("simulated guard")
                    except PermissionError:
                        pass

                self.host.at_step = deny_effect
                result = self.supervisor.run(ticket, image)
                self.assertEqual(attempts, [operation])
                self.assertIn("eof", self.host.workers[0].operations)
                self.assertIs(result.refusal, probe.Refusal.ISOLATION_VIOLATION)
                self.assertIsNone(result.payload)

    def test_cleanup_failure_and_abnormal_exit_each_suppress_candidate(self):
        for host_setting, value in (("clean", False), ("exit_status", 7)):
            with self.subTest(setting=host_setting):
                self.setUp()
                setattr(self.host, host_setting, value)
                ticket, image = self.first()
                result = self.supervisor.run(ticket, image)
                self.assertIs(result.refusal, probe.Refusal.CLEANUP_UNCONFIRMED)
                self.assertIsNone(result.payload)

    def test_wrong_v1_request_publishes_nothing(self):
        original = self.host.candidate

        def wrong_request(assignment):
            payload = original(assignment)
            return payload.replace(assignment.ticket.request_id.encode("ascii"), b"req-" + b"f" * 32)

        self.host.candidate = wrong_request
        ticket, image = self.first()
        result = self.supervisor.run(ticket, image)
        self.assertIs(result.refusal, probe.Refusal.V1_REFUSED)
        self.assertIsNone(result.payload)

"""Deterministic source definitions for the isolated S04 Python host lane."""

from dataclasses import replace
import hashlib
import json
import unittest
from unittest.mock import patch

from tests.s04_fake_service import harness as h


_PORT = 31507
_TOKEN = b"a" * 64
_REQUEST = b"request-synthetic-complete-001"
_IMAGE = b"image-synthetic-complete-001"


def _plan():
    return h.Plan("F01", _REQUEST, _IMAGE)


class Clock:
    now = 0

    def __call__(self):
        return self.now


def _wire(body, *, change=None, start=None, extra=()):
    rows = {
        b"Host": b"10.0.2.2:31507",
        b"Content-Length": str(len(body)).encode(),
        b"Content-Type": b"image/png",
        b"Connection": b"close",
        b"X-PantryProof-Test-Version": b"1",
        b"X-PantryProof-Test-Profile": b"FIXTURE",
        b"X-PantryProof-Request-Id": _REQUEST,
        b"X-PantryProof-Image-Id": _IMAGE,
        b"Authorization": b"Bearer " + _TOKEN,
    }
    rows.update(change or {})
    header = b"".join(name + b": " + value + b"\r\n" for name, value in (*rows.items(), *extra))
    return (start or b"POST /s04/v1/fixture-presentation HTTP/1.1") + b"\r\n" + header + b"\r\n" + body


def _feed(reader, data, step=h._IO_CHUNK):
    pos = 0
    result = None
    while pos < len(data):
        amount = min(reader.read_size(), step, len(data) - pos)
        if not amount:
            raise h.Refusal(None)
        result = reader.feed(data[pos:pos + amount])
        pos += amount
    return result


class SourceOnlyTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.run_scope = h.Run(_PORT, _TOKEN, _plan(), 0, clock=self.clock)
        self.addCleanup(self.run_scope.close)
        self.g1, self.g2 = (item.encoded for item in h._load_images())

    def assert_refusal(self, status, fn, *args):
        with self.assertRaises(h.Refusal) as caught:
            fn(*args)
        self.assertEqual(caught.exception.status, status)

    def parse(self, raw, step=h._IO_CHUNK):
        return _feed(self.run_scope.reader(), raw, step)

    def test_one_bounded_generated_request_and_exact_frozen_response(self):
        request = self.parse(_wire(self.g1), step=17)
        self.assertEqual((request.request_id, request.image_id, request.body), (_REQUEST, _IMAGE, self.g1))
        ticket = self.run_scope.admit(request, h._INGRESS_NS)
        head, envelope = self.run_scope.reply(ticket).split(b"\r\n\r\n", 1)
        original = (h._CANONICAL / "fixtures/01-complete-extracted-receipt.json").read_bytes()
        self.assertEqual(envelope, original[150:6243])
        self.assertIn(b"Content-Length: 6093", head)
        self.assertIn(b"X-PantryProof-Test-Profile: FIXTURE", head)
        self.assertNotIn(_TOKEN, head)
        self.assertNotIn(b"Authorization", head)

    def test_method_route_authority_version_profile_and_token(self):
        for changed, start, status in (
            ({}, b"GET /s04/v1/fixture-presentation HTTP/1.1", 400),
            ({}, b"POST /s04/v1/fixture-presentation?x=1 HTTP/1.1", 400),
            ({b"Host": b"127.0.0.1:31507"}, None, 403),
            ({b"X-PantryProof-Test-Version": b"2"}, None, 400),
            ({b"X-PantryProof-Test-Profile": b"LIVE"}, None, 403),
            ({b"Authorization": b"Bearer " + b"b" * 64}, None, 403),
        ):
            with self.subTest(status=status):
                self.assert_refusal(status, self.parse, _wire(self.g1, change=changed, start=start))
        self.assertEqual(self.run_scope._records, {})

    def test_malformed_framing_and_header_caps(self):
        requests = (
            _wire(b"", extra=((b"content-length", b"0"),)),
            _wire(self.g1, extra=((b"Transfer-Encoding", b"chunked"),)),
            _wire(self.g1, extra=((b"Expect", b"100-continue"),)),
            _wire(self.g1, change={b"Content-Length": b"01352"}),
            _wire(self.g1, change={b"Content-Length": b"+1352"}),
            _wire(self.g1, change={b"Content-Length": b"1352,1352"}),
            _wire(self.g1, change={b"Content-Length": b"1352\t"}),
            _wire(self.g1).replace(b"Host: ", b"Host : "),
            _wire(self.g1).replace(b"Host: ", b"Host:  "),
            _wire(self.g1).replace(b"\r\nHost:", b"\nHost:", 1),
            b"X" * 513,
            _wire(b"", extra=((b"X" * 510, b"y"),)),
            _wire(b"", extra=tuple((f"Test-{i}".encode(), b"x" * 450) for i in range(10))),
            _wire(b"", extra=tuple((f"Test-{i}".encode(), b"x") for i in range(25))),
        )
        for i, raw in enumerate(requests):
            with self.subTest(case=i):
                self.assert_refusal(None, self.parse, raw)
        self.assertEqual(self.run_scope._records, {})

    def test_unapproved_headers_encoding_and_body_size(self):
        for raw, status in (
            (_wire(b"", change={b"Content-Length": b"32769"}), 413),
            (_wire(b"", change={b"Content-Length": b"9" * 100}), 413),
            (_wire(self.g1, extra=((b"Content-Encoding", b"gzip"),)), 415),
            (_wire(self.g1, change={b"Content-Type": b"application/octet-stream"}), 415),
            (_wire(self.g1, extra=((b"User-Agent", b"synthetic"),)), 400),
        ):
            with self.subTest(status=status):
                self.assert_refusal(status, self.parse, raw)

    def test_partial_body_and_observed_surplus_create_no_reservation(self):
        self.assertIsNone(self.parse(_wire(self.g1)[:-1], step=29))
        self.assert_refusal(None, self.parse, _wire(self.g1) + b"!")
        self.assertEqual(self.run_scope._records, {})

    def test_wrong_ids_and_generated_identity(self):
        self.assert_refusal(400, self.parse, _wire(self.g1, change={b"X-PantryProof-Image-Id": b"bad/id"}))
        for request, status in (
            (h.Request(b"different", _IMAGE, self.g1), 400),
            (h.Request(_REQUEST, b"different", self.g1), 400),
            (h.Request(_REQUEST, _IMAGE, self.g2), 403),
            (h.Request(_REQUEST, _IMAGE, self.g1[:-1] + b"\x00"), 415),
        ):
            with self.subTest(status=status):
                self.assert_refusal(status, self.run_scope.admit, request, h._INGRESS_NS)
        self.assertEqual(self.run_scope._records, {})

    def test_png_profile_and_crc(self):
        for approved in h._load_images():
            self.assertEqual(h._png_rgb(approved.encoded), (approved.rgb_sha256, approved.adler32))
            for raw in (approved.encoded[:-1], approved.encoded + b"\x00",
                        approved.encoded[:40] + bytes([approved.encoded[40] ^ 1]) + approved.encoded[41:]):
                with self.subTest(image=approved.name):
                    self.assert_refusal(400, h._png_rgb, raw)

    def test_repeats_conflicts_and_disconnect_keep_tombstone(self):
        request = h.Request(_REQUEST, _IMAGE, self.g1)
        ticket = self.run_scope.admit(request, h._INGRESS_NS)
        self.assert_refusal(409, self.run_scope.admit, request, h._INGRESS_NS)
        self.assert_refusal(409, self.run_scope.admit,
                            h.Request(_REQUEST, b"changed-id", self.g2), h._INGRESS_NS)
        self.run_scope.complete(ticket)
        self.assert_refusal(409, self.run_scope.admit, request, h._INGRESS_NS)
        self.assertEqual(len(self.run_scope._records), 1)
        self.assertIsNone(self.run_scope.active)

    def test_capacity_refuses_without_reserving(self):
        self.run_scope._records.update((f"old-{i}".encode(), (_IMAGE, "G1")) for i in range(32))
        request = h.Request(_REQUEST, _IMAGE, self.g1)
        self.assert_refusal(503, self.run_scope.admit, request, h._INGRESS_NS)
        self.assertNotIn(_REQUEST, self.run_scope._records)
        self.assert_refusal(409, self.run_scope.admit,
                            replace(request, request_id=b"old-0"), h._INGRESS_NS)

    def test_ingress_and_operation_expiry_at_equality(self):
        request = h.Request(_REQUEST, _IMAGE, self.g1)
        self.clock.now = h._INGRESS_NS
        self.assert_refusal(None, self.run_scope.admit, request, h._INGRESS_NS)
        self.clock.now -= 1
        admitted = self.run_scope.admit(request, h._INGRESS_NS)
        self.clock.now = admitted.expires - 1
        self.assertTrue(self.run_scope.reply(admitted).startswith(b"HTTP/1.1 200"))
        self.clock.now += 1
        self.assert_refusal(None, self.run_scope.reply, admitted)
        self.assertEqual(len(self.run_scope._records), 1)

    def test_cancel_and_run_expiry_release_in_memory_state(self):
        request = h.Request(_REQUEST, _IMAGE, self.g1)
        admitted = self.run_scope.admit(request, h._INGRESS_NS)
        self.clock.now = self.run_scope.expires
        self.assert_refusal(None, self.run_scope.reader)
        self.assert_refusal(None, self.run_scope.reply, admitted)
        self.run_scope.close()
        self.assertEqual((self.run_scope._token, self.run_scope._body, self.run_scope._records), (b"", b"", {}))
        self.assertEqual(self.run_scope._images, ())
        self.assertIsNone(self.run_scope.active)

    def test_refusals_are_bodyless_and_cannot_echo_request_values(self):
        for status in (400, 403, 409, 413, 415, 500, 503):
            raw = h.refusal_bytes(status)
            headers, body = raw.split(b"\r\n\r\n")
            self.assertEqual(headers.split(b"\r\n")[1:], [b"Content-Length: 0", b"Connection: close"])
            self.assertEqual(body, b"")
            self.assertNotIn(_TOKEN, raw)
            self.assertNotIn(_REQUEST, raw)

    def test_fixture_catalogue_and_expanded_negative_are_frozen(self):
        catalogue = json.loads((h._ROOT / "vector_manifest.json").read_bytes())
        self.assertEqual([sum(row["tier"] == tier for row in catalogue["vectors"].values())
                          for tier in ("initial", "expanded", "deferred")], [23, 3, 2])
        for name, case in catalogue["fixtures"].items():
            with self.subTest(fixture=name):
                plan = h.Plan(name, case["requestId"].encode(), case["imageId"].encode(),
                              expanded_vector="B14" if name == "F09" else None)
                h._valid_plan(plan)
                exact = h._load_fixture(plan)
                self.assertEqual(hashlib.sha256(exact).hexdigest().upper(), case["sha256"])
                if name == "F05":
                    self.assertIn(b'"0.750"', exact)
                if name == "F09":
                    with self.assertRaises(h.InputError):
                        h._valid_plan(replace(plan, expanded_vector=None))
        with self.assertRaises(h.InputError):
            h._load_fixture(replace(_plan(), request_id=b"other-expected-id"))

    def test_simulated_actions_are_out_of_band(self):
        request = h.Request(_REQUEST, _IMAGE, self.g1)
        for behavior, status, vector in (
            (h.Behavior.UNAVAILABLE, 503, None),
            (h.Behavior.EXPANDED_FAILURE, 500, "B17"),
            (h.Behavior.DISCONNECT, None, None),
        ):
            with self.subTest(behavior=behavior):
                run = h.Run(_PORT, _TOKEN, replace(_plan(), behavior=behavior, expanded_vector=vector),
                            0, clock=self.clock)
                self.addCleanup(run.close)
                admission = run.admit(request, h._INGRESS_NS)
                if status is None:
                    self.assert_refusal(None, run.reply, admission)
                else:
                    self.assertEqual(run.reply(admission), h.refusal_bytes(status))

    def test_watchdog_cutoffs_and_torn_record(self):
        ingress = (1, 60000, _PORT, 1, 2000, 0, 0, 0, 0)
        operation = (1, 60000, _PORT, 1, 5000, 0, 0, 1, 5000)
        self.assertTrue(h._watch_valid(ingress, None, 1999))
        self.assertFalse(h._watch_valid(ingress, None, 2000))
        self.assertTrue(h._watch_valid(operation, ingress, 2000))
        self.assertFalse(h._watch_valid(operation, operation, 5000))
        self.assertFalse(h._watch_valid(operation[:-1] + (4000,), ingress, 1000))
        self.assertFalse(h._watch_valid((0,) * 9, operation, 1000))

    def test_pure_request_and_reply_have_no_socket_worker_or_inventory_effect(self):
        with (patch("socket.socket", side_effect=AssertionError("socket")),
              patch("multiprocessing.process.BaseProcess.start", side_effect=AssertionError("worker"))):
            request = self.parse(_wire(self.g1))
            admission = self.run_scope.admit(request, h._INGRESS_NS)
            self.assertTrue(self.run_scope.reply(admission).startswith(b"HTTP/1.1 200"))
        import ast
        tree = ast.parse(h.Path(h.__file__).read_bytes())
        project_imports = [node.module for node in ast.walk(tree)
                           if isinstance(node, ast.ImportFrom) and node.module
                           and node.module.startswith("pipeline")]
        self.assertEqual(project_imports, ["pipeline.presentation_v1.conformance"])

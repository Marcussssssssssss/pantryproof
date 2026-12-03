"""Deterministic P03 tests. Fixture bytes are built only inside test calls."""

import binascii
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from itertools import count
import math
import struct
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch
import zlib

from pipeline import gate_c_local_ocr_v0 as boundary
from pipeline.contracts import SourceProcessingStatus
from pipeline.ocr_adapter import adapt_paddleocr_result


_WIDTH, _HEIGHT = 1100, 700
_ROW = _WIDTH * 3
_ENCODED_LENGTH = 2_310_943
_SIGNATURE = bytes.fromhex("89504E470D0A1A0A")
_POSITIVES = {
    "A": (
        "5AAC9FBFBC1240CC603FEB371CDA2C32DF732D74D7ECDF650D905B2EF3EBB9D2",
        "EE467AE317140ED420937674CB57AA0A89D32EE097ACFB9484D6B722A2A9F2D5",
        "F31062AEDDB414D7DA034E6B78A724130567BD47F25CE083E0EEF3AD6F0BCC7C",
    ),
    "B": (
        "D209F92E11EAE564FA9EABC500DF0E8A0DE115399B6457859D83C1EA44A37F0D",
        "FE4C67D092598A1DA0391687632E1A8547A0441C03DCF1EC714A7FBFB816665A",
        "9E7147F0349158EAB93E2891E5AF3529A84083FDC3B0156F2E24774922299E48",
    ),
}
_MUTATIONS = (
    ("BAD-SIGNATURE", 2_310_943, "584585AC91E88B91B9AEB44776C3B3F2D9704453F762931210E2B9D3AFDDE966", "PNG_MALFORMED"),
    ("BAD-DIMENSIONS", 2_310_943, "099EFBD4D7C334D2AA0672907DE28C5FB8A20060F41BA0768B1812C52A0BB6EB", "PNG_PROFILE_UNSUPPORTED"),
    ("BAD-COLOUR", 2_310_943, "95B951E413DB672A32895DECBAE08A7ADE83E60E53867068DE612BA03576B2A8", "PNG_PROFILE_UNSUPPORTED"),
    ("BAD-CRC", 2_310_943, "1D6733C05691305FDEEE4E36E0BEEEEC726E1B8C2D539702898D8713D973F30C", "PNG_CRC_MISMATCH"),
    ("TRUNCATED", 2_310_942, "0F93C1B49C5F91D6779B1DB70E5E88FAD2AD2E95C76ECECF316F231454237008", "PNG_MALFORMED"),
    ("TRAILING", 2_310_944, "186080E8BA2C2C222F8D819D13DD67D9E0BD523B33AEB9CB24AD5E4FAD4348AB", "PNG_TRAILING_DATA"),
    ("INFLATE-OVER", 2_310_944, "F0F7F91B7D6BDA37FA22F06610299ED340217B34B0BC899C2349CDD2972D37DF", "PNG_INFLATE_LIMIT"),
    ("INFLATE-SHORT", 2_310_942, "537D83F61EF8CDF59CD4E1D4F1AB8E2A4455EAA5C8E2C16241C3A2AD5F42805E", "PNG_INFLATE_LENGTH"),
    ("ZLIB-TRUNCATED", 2_310_942, "35F8FB24BA9D0C43D9A958FB9B21DE4DAA35BBC229BBD0FAFBEE704156AED50E", "PNG_INFLATE_TRUNCATED"),
    ("ZLIB-CONCAT", 2_310_954, "A522950727F80A51FDD4100C03F52D1CF6B590F88975DEA0B47AEC29E3E5BB94", "PNG_ZLIB_TRAILING_DATA"),
    ("BAD-FILTER", 2_310_943, "8C7DE27DC6BBB46E9D7A6EB12461018472B0C94A3D57D14B9C12E47A8D403218", "PNG_FILTER_INVALID"),
    ("IDAT-64", 2_311_699, "E7E8C06BBF9562852125A02E686E96AD88FA8BB9952B298FF4851240ECE3D6FD", None),
    ("IDAT-65", 2_311_711, "069E7E72DB21A84DFF7FD2FF0927C7706DD5DB7851965ADD62C52EACBD21ADB7", "PNG_CHUNK_LIMIT"),
)


def _digest(value):
    return sha256(value).hexdigest().upper()


def _row(y, name):
    dr, dg, db = (0, 1, 2) if name == "A" else (23, 60, 99)
    return bytes(
        component
        for x in range(_WIDTH)
        for component in (
            (x + 17 * y + dr) % 256,
            (3 * x + 5 * y + dg) % 256,
            (7 * x + 11 * y + db) % 256,
        )
    )


def _filter_row(current, previous, mode):
    if mode == 0:
        return current
    filtered = bytearray(_ROW)
    for i, value in enumerate(current):
        left = current[i - 3] if i >= 3 else 0
        above = previous[i]
        diagonal = previous[i - 3] if i >= 3 else 0
        if mode == 1:
            predictor = left
        elif mode == 2:
            predictor = above
        elif mode == 3:
            predictor = (left + above) // 2
        else:
            distances = (abs(above - diagonal), abs(left - diagonal), abs(left + above - 2 * diagonal))
            predictor = (left, above, diagonal)[distances.index(min(distances))]
        filtered[i] = (value - predictor) % 256
    return filtered


@lru_cache(maxsize=2)
def _scanlines(name):
    result = bytearray()
    previous = bytes(_ROW)
    for y in range(_HEIGHT):
        current = _row(y, name)
        mode = 0 if name == "A" else y % 5
        result.append(mode)
        result.extend(_filter_row(current, previous, mode))
        previous = current
    return bytes(result)


def _stored_zlib(scanlines):
    stream = bytearray.fromhex("78 01")
    for offset in range(0, len(scanlines), 65_535):
        block = scanlines[offset:offset + 65_535]
        final = offset + len(block) == len(scanlines)
        stream.extend(struct.pack("<BHH", final, len(block), len(block) ^ 0xffff))
        stream.extend(block)
    stream.extend(struct.pack(">I", zlib.adler32(scanlines)))
    return bytes(stream)


def _chunk(kind, payload):
    crc = binascii.crc32(payload, binascii.crc32(kind))
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)


def _png(stream, *, width=_WIDTH, colour=2, idat=1):
    ihdr = struct.pack(">II5B", width, _HEIGHT, 8, colour, 0, 0, 0)
    chunks = [_SIGNATURE, _chunk(b"IHDR", ihdr)]
    chunks.extend(_chunk(b"IDAT", stream[i:i + 1]) for i in range(idat - 1))
    chunks.append(_chunk(b"IDAT", stream[idat - 1:]))
    chunks.append(_chunk(b"IEND", b""))
    return b"".join(chunks)


@lru_cache(maxsize=2)
def _fixture(name):
    return _png(_stored_zlib(_scanlines(name)))


def _mutation(name, a, scanlines, stream):
    match name:
        case "BAD-SIGNATURE":
            return b"\0" + a[1:]
        case "BAD-DIMENSIONS":
            return _png(stream, width=1101)
        case "BAD-COLOUR":
            return _png(stream, colour=6)
        case "BAD-CRC":
            first_crc_byte = 8 + 25 + 8 + len(stream)
            return a[:first_crc_byte] + bytes((a[first_crc_byte] ^ 1,)) + a[first_crc_byte + 1:]
        case "TRUNCATED":
            return a[:-1]
        case "TRAILING":
            return a + b"\0"
        case "INFLATE-OVER":
            return _png(_stored_zlib(scanlines + b"\0"))
        case "INFLATE-SHORT":
            return _png(_stored_zlib(scanlines[:-1]))
        case "ZLIB-TRUNCATED":
            return _png(stream[:-1])
        case "ZLIB-CONCAT":
            return _png(stream + bytes.fromhex("78 01 01 00 00 FF FF 00 00 00 01"))
        case "BAD-FILTER":
            return _png(_stored_zlib(b"\x05" + scanlines[1:]))
        case "IDAT-64":
            return _png(stream, idat=64)
        case "IDAT-65":
            return _png(stream, idat=65)
    raise AssertionError("Unknown C02 case")


def _mock_result(name):
    if name == "A":
        return ({
            "rec_texts": ("  MOCK ALPHA  ", "TOTAL 0.75"),
            "rec_scores": (0.875, None),
            "rec_polys": (((10, 20), (96, 20), (96, 43), (10, 43)), None),
            "rec_boxes": (None, (100, 80, 190, 104)),
        },)
    return ({
        "rec_texts": ("MOCK BETA",),
        "dt_polys": (((30, 35), (65, 35), (51, 52)),),
    },)


def _mock_regions(texts):
    return ({"rec_texts": texts, "rec_boxes": ((0, 0, 1100, 700),) * len(texts)},)


class P03Tests(unittest.TestCase):
    def setUp(self):
        self.profile = boundary.MockOcrProfile()
        self.owner = boundary.MockOcrOwner(self.profile)
        self.calls = 0
        suffixes = count(1)
        entropy = patch.object(boundary, "token_hex", side_effect=lambda _: f"{next(suffixes):032x}")
        entropy.start()
        self.addCleanup(entropy.stop)
        self.addCleanup(_fixture.cache_clear)
        self.addCleanup(_scanlines.cache_clear)

    def issue(self, name="A", *, length=_ENCODED_LENGTH, digest=None, deadline=None):
        return self.owner.issue(
            encoded_length=length,
            encoded_sha256=_POSITIVES[name][0] if digest is None else digest,
            deadline_ns=deadline,
        )

    def dispatch(self, ticket, engine, *, encoded=None, profile=None, owner=None):
        return boundary.run_gate_c_local_ocr_v0(
            image_bytes=_fixture("A") if encoded is None else encoded,
            owner=self.owner if owner is None else owner,
            attempt=ticket,
            profile=self.profile if profile is None else profile,
            mock_engine=engine,
        )

    def refusal(self, code, operation, *args, **kwargs):
        with self.assertRaises(boundary.LocalOcrRefusal) as raised:
            operation(*args, **kwargs)
        exception = raised.exception
        self.assertEqual(exception.code, code)
        self.assertEqual(exception.args, (code,))
        self.assertIsNone(exception.__cause__)
        self.assertIsNone(exception.__context__)

    def empty(self, _view):
        self.calls += 1
        return ({"rec_texts": ()},)

    def test_positive_fixture_identities_and_original_adapter_output(self):
        expected_geometry = {
            "A": (
                ((10, 20), (96, 20), (96, 43), (10, 43)),
                ((100, 80), (190, 80), (190, 104), (100, 104)),
            ),
            "B": (((30, 35), (65, 35), (51, 52)),),
        }
        for name, hashes in _POSITIVES.items():
            with self.subTest(name=name):
                encoded = _fixture(name)
                self.assertEqual((len(encoded), _digest(encoded)), (_ENCODED_LENGTH, hashes[0]))
                self.assertEqual(len(_scanlines(name)), 2_310_700)
                ticket = self.issue(name)
                backing = []
                adapted = []
                supplied = _mock_result(name)

                def engine(view):
                    self.assertTrue(view.readonly)
                    self.assertEqual((view.format, view.shape, view.strides), ("B", (700, 1100, 3), (3300, 3, 1)))
                    self.assertEqual(view.nbytes, 2_310_000)
                    self.assertIs(type(view.obj), bytes)
                    self.assertEqual(_digest(view.obj), hashes[2])
                    self.assertEqual(view.obj[:3], bytes(reversed(_row(0, name)[:3])))
                    backing.append(view)
                    return supplied

                def adapt(mapping, **context):
                    self.assertIs(mapping, supplied[0])
                    self.assertEqual(context["receipt_id"], ticket.receipt_id)
                    self.assertEqual(context["image_id"], ticket.image_id)
                    self.assertNotIn("source_image_path", context)
                    source = adapt_paddleocr_result(mapping, **context)
                    adapted.append(source)
                    return source

                with patch.object(boundary, "adapt_paddleocr_result", side_effect=adapt) as adapter:
                    witness = self.dispatch(ticket, engine, encoded=encoded)
                adapter.assert_called_once()
                self.assertEqual(len(backing), 1)
                with self.assertRaises(ValueError):
                    _ = backing[0].obj
                self.assertIs(witness.attempt, ticket)
                self.assertIs(witness.source, adapted[0])
                self.assertEqual(witness.rgb_sha256.upper(), hashes[1])
                self.assertEqual(witness.bgr_sha256.upper(), hashes[2])
                self.assertEqual(witness.attempt.profile.transform_revision, "P03-RGB8-TO-BGR8-1")
                self.assertIs(witness.source.processing_status, SourceProcessingStatus.OCR_COMPLETED)
                self.assertIsNone(witness.source.provenance.content_sha256)
                tokens = witness.source.tokens
                self.assertEqual(tuple(t.original_text for t in tokens), supplied[0]["rec_texts"])
                self.assertEqual(tuple(t.token_id for t in tokens), tuple(
                    f"{ticket.receipt_id}:paddleocr:{i:06d}" for i in range(len(tokens))
                ))
                self.assertEqual(tuple(t.raw_confidence for t in tokens), (0.875, None) if name == "A" else (None,))
                actual_geometry = tuple(tuple((p.x, p.y) for p in t.polygon) for t in tokens)
                self.assertEqual(actual_geometry, expected_geometry[name])

    def test_all_pinned_mutations_and_chunk_boundaries(self):
        a = _fixture("A")
        rows = _scanlines("A")
        stream = _stored_zlib(rows)
        for name, length, digest, refusal in _MUTATIONS:
            with self.subTest(name=name):
                encoded = _mutation(name, a, rows, stream)
                self.assertEqual((len(encoded), _digest(encoded)), (length, digest))
                if refusal is None:
                    self.assertEqual(boundary._idat_payload(encoded), stream)
                    bgr, rgb_digest, bgr_digest = boundary._decode_png(encoded)
                    self.assertEqual(len(bgr), 2_310_000)
                    self.assertEqual((rgb_digest.upper(), bgr_digest.upper()), _POSITIVES["A"][1:])
                else:
                    ticket = self.issue(length=length, digest=digest)
                    mock = Mock()
                    self.refusal(refusal, self.dispatch, ticket, mock, encoded=encoded)
                    mock.assert_not_called()

    def test_framing_crc_refusal_never_enters_inflate(self):
        a = _fixture("A")
        stream = _stored_zlib(_scanlines("A"))
        with patch.object(boundary.zlib, "decompressobj") as inflate:
            for name, code in (
                ("BAD-CRC", "PNG_CRC_MISMATCH"),
                ("TRUNCATED", "PNG_MALFORMED"),
                ("TRAILING", "PNG_TRAILING_DATA"),
                ("IDAT-65", "PNG_CHUNK_LIMIT"),
            ):
                with self.subTest(name=name):
                    self.refusal(code, boundary._decode_png, _mutation(name, a, _scanlines("A"), stream))
        inflate.assert_not_called()

    def test_inflate_reserves_one_overflow_detection_byte(self):
        a = _fixture("A")
        real_inflater = zlib.decompressobj(15)

        class InflateProbe:
            decompress = Mock(wraps=real_inflater.decompress)
            flush = Mock(side_effect=AssertionError("Unexpected unbounded flush"))

            def __getattr__(self, name):
                return getattr(real_inflater, name)

        probe = InflateProbe()
        with patch.object(boundary.zlib, "decompressobj", return_value=probe) as factory:
            self.assertEqual(len(boundary._inflate_png(a)), 2_310_700)
        factory.assert_called_once_with(15)
        probe.decompress.assert_called_once_with(_stored_zlib(_scanlines("A")), 2_310_701)
        probe.flush.assert_not_called()
        self.assertEqual(
            2_400_000 + 2_399_943 + 2_310_700 + 2_400_000 + 2_400_000,
            11_910_643,
        )

    def test_input_type_bounds_expected_length_and_expected_digest(self):
        class BytesSubclass(bytes):
            pass

        for invalid in (bytearray(58), memoryview(bytes(58)), BytesSubclass(58), None):
            with self.subTest(kind=type(invalid)):
                self.refusal("INPUT_TYPE", boundary._check_encoded_input, invalid)
        for length in (57, 2_400_001):
            self.refusal("INPUT_SIZE_LIMIT", boundary._check_encoded_input, bytes(length))
        for length in (58, 2_400_000):
            boundary._check_encoded_input(bytes(length))

        mock = Mock()
        with patch.object(boundary, "_decode_png") as parse:
            self.refusal("INPUT_LENGTH_MISMATCH", self.dispatch, self.issue(length=_ENCODED_LENGTH + 1), mock)
            self.refusal("INPUT_DIGEST_MISMATCH", self.dispatch, self.issue(digest=_POSITIVES["B"][0]), mock)
        parse.assert_not_called()
        mock.assert_not_called()

    def test_maximum_mock_populations_and_coordinates(self):
        polygon = ((0, 0), (1100, 0), (1100, 700), (0, 700)) * 2
        mapping = {
            "rec_texts": ("X" * 128,) * 128,
            "rec_scores": (-0.0, 1.0) * 64,
            "rec_polys": (polygon,) * 128,
            "dt_polys": (polygon,) * 128,
            "rec_boxes": ((0, 0, 1100, 700),) * 128,
        }
        self.assertIs(boundary._check_mock_result((mapping,)), mapping)
        source = self.dispatch(self.issue(), lambda _: (mapping,)).source
        self.assertEqual(len(source.tokens), 128)
        self.assertEqual(sum(len(t.polygon) for t in source.tokens), 1024)
        self.assertEqual(math.copysign(1, source.tokens[0].raw_confidence), -1)
        self.assertEqual(source.tokens[-1].raw_confidence, 1.0)

    def test_mock_text_work_budgets(self):
        # Four-byte codepoints reach the UTF-8 aggregate independently.
        astral = "\U0001f600"
        exact = (
            ("x" * 256,),
            ("x" * 256,) * 64,
            (astral * 256,) * 48,
        )
        for texts in exact:
            mapping = _mock_regions(texts)
            self.assertIs(boundary._check_mock_result(mapping), mapping[0])
        for texts in (
            ("x" * 257,),
            ("x" * 256,) * 64 + ("x",),
            (astral * 256,) * 48 + ("x",),
        ):
            self.refusal("MOCK_RESULT_LIMIT", boundary._check_mock_result, _mock_regions(texts))
        for text in ("", " \t ", "\ud800", 1):
            self.refusal("MOCK_RESULT_MALFORMED", boundary._check_mock_result, _mock_regions((text,)))

    def test_closed_mock_shape_and_all_geometry_alternatives(self):
        triangle = ((0, 0), (1100, 0), (0, 700))
        malformed = (
            [],
            (),
            ([],),
            ({},),
            ({"rec_texts": []},),
            ({"rec_texts": (), "foreign": ()},),
            ({"rec_texts": (), 1: None},),
            ({"rec_texts": (), "x" * 11: None},),
            ({"rec_texts": ("A",)},),
            ({"rec_texts": ("A",), "rec_scores": (), "rec_polys": (triangle,)},),
            ({"rec_texts": ("A",), "rec_polys": (((0, 0), (1, 1)),)},),
            ({"rec_texts": ("A",), "rec_polys": (triangle,), "rec_boxes": ((0, 0, 0, 1),)},),
            ({"rec_texts": ("A",), "rec_polys": (triangle,), "dt_polys": (((0, 0), (-1, 0), (0, 2)),)},),
        )
        for result in malformed:
            with self.subTest(result=result):
                self.refusal("MOCK_RESULT_MALFORMED", boundary._check_mock_result, result)
        edge_polygon = lambda x, y: ({"rec_texts": ("A",), "rec_polys": (((0, 0), (x, y), (0, 1)),)},)
        for x, y in ((1101, 1), (1, 701), (True, 1), (float("nan"), 1), (1 << 80, 1)):
            self.refusal("MOCK_RESULT_MALFORMED", boundary._check_mock_result, edge_polygon(x, y))
        for result in (
            ({"rec_texts": ()},) * 2,
            _mock_regions(("X",) * 129),
            ({"rec_texts": (), "dt_polys": (None,) * 129},),
            ({"rec_texts": ("A",), "rec_polys": ((triangle * 3),)},),
            ({key: () for key in ("rec_texts", "rec_scores", "rec_polys", "dt_polys", "rec_boxes", "extra")},),
        ):
            self.refusal("MOCK_RESULT_LIMIT", boundary._check_mock_result, result)
        fallback = ({"rec_texts": ("A",), "rec_polys": ((),), "dt_polys": (triangle,)},)
        self.assertIs(boundary._check_mock_result(fallback), fallback[0])

    def test_score_admission_and_null_empty_recognition(self):
        for rejected in (0, True, "0.5", -0.01, 1.01, float("inf"), float("nan")):
            result = _mock_regions(("A",))
            result[0]["rec_scores"] = (rejected,)
            self.refusal("MOCK_SCORE_INVALID", boundary._check_mock_result, result)
        for optional in ({}, {"rec_scores": None}, {"rec_scores": (), "dt_polys": ()}):
            result = ({"rec_texts": (), **optional},)
            self.assertIs(boundary._check_mock_result(result), result[0])
        current = self.dispatch(self.issue(), self.empty)
        self.assertEqual(current.source.tokens, ())
        self.assertIs(current.source.processing_status, SourceProcessingStatus.OCR_COMPLETED)
        self.assertEqual(self.calls, 1)

    def test_ticket_profile_and_owner_require_original_identity(self):
        with patch.object(boundary, "token_hex", side_effect=[f"{i:032x}" for i in range(1, 5)]) as entropy:
            ticket = self.issue()
        self.assertEqual(entropy.call_count, 4)
        self.assertEqual(
            (ticket.request_id, ticket.image_id, ticket.receipt_id, ticket.attempt_id),
            tuple(f"{prefix}-{i:032x}" for i, prefix in enumerate(("req", "img", "rct", "att"), 1)),
        )
        self.refusal("BINDING_MISMATCH", self.dispatch, replace(ticket), self.empty)
        for key in ("request_id", "image_id", "receipt_id", "attempt_id"):
            changed = replace(ticket, **{key: getattr(ticket, key)[:-1] + "f"})
            self.refusal("BINDING_MISMATCH", self.dispatch, changed, self.empty)
        self.refusal("BINDING_MISMATCH", self.dispatch, ticket, self.empty, profile=boundary.MockOcrProfile())
        foreign_owner = boundary.MockOcrOwner(self.profile)
        self.refusal("BINDING_MISMATCH", self.dispatch, ticket, self.empty, owner=foreign_owner)
        self.assertEqual(self.calls, 0)
        self.assertIs(self.dispatch(ticket, self.empty).attempt, ticket)
        self.refusal("ATTEMPT_DUPLICATE", self.dispatch, ticket, self.empty)
        self.assertEqual(self.calls, 1)

    def test_before_dispatch_cancellation_and_deadline_equality(self):
        cancelled = self.issue()
        self.assertTrue(self.owner.cancel(cancelled))
        self.refusal("ATTEMPT_CANCELLED", self.dispatch, cancelled, self.empty)
        expired = self.issue(deadline=40)
        with patch.object(boundary, "monotonic_ns", return_value=40):
            self.refusal("ATTEMPT_EXPIRED", self.dispatch, expired, self.empty)
        both = self.issue(deadline=40)
        self.assertTrue(self.owner.cancel(both))
        with patch.object(boundary, "monotonic_ns", return_value=40):
            self.refusal("ATTEMPT_CANCELLED", self.dispatch, both, self.empty)
        stale = self.issue(deadline=40)
        self.assertTrue(self.owner.cancel(stale))
        self.issue()
        with patch.object(boundary, "monotonic_ns", return_value=40):
            self.refusal("ATTEMPT_STALE", self.dispatch, stale, self.empty)
        self.assertEqual(self.calls, 0)

    def test_concurrent_duplicate_and_cancellation_during_mock(self):
        ticket = self.issue()
        entered, may_return = Event(), Event()
        outcomes = []

        def engine(view):
            self.calls += 1
            entered.set()
            if not may_return.wait(10):
                raise AssertionError("Mock barrier was not released")
            return ({"rec_texts": ()},)

        def run():
            try:
                outcomes.append(self.dispatch(ticket, engine))
            except boundary.LocalOcrRefusal as error:
                outcomes.append(error.code)

        worker = Thread(target=run, daemon=True)
        with patch.object(boundary, "adapt_paddleocr_result") as adapter:
            worker.start()
            try:
                self.assertTrue(entered.wait(10))
                # Acquire nonblocking so an erroneous held owner lock cannot hang a test.
                self.assertTrue(self.owner._lock.acquire(blocking=False))
                self.owner._lock.release()
                self.refusal("ATTEMPT_DUPLICATE", self.dispatch, ticket, self.empty)
                self.assertTrue(self.owner.cancel(ticket))
            finally:
                may_return.set()
                worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcomes, ["ATTEMPT_CANCELLED"])
        self.assertEqual(self.calls, 1)
        adapter.assert_not_called()

    def test_stale_during_mock_does_not_retire_replacement(self):
        old = self.issue()
        replacement = []

        def superseded(view):
            self.calls += 1
            self.assertTrue(self.owner._lock.acquire(blocking=False))
            self.owner._lock.release()
            replacement.append(self.issue())
            return ({"rec_texts": ()},)

        with patch.object(boundary, "adapt_paddleocr_result") as adapter:
            self.refusal("ATTEMPT_STALE", self.dispatch, old, superseded)
        adapter.assert_not_called()
        self.assertIs(self.dispatch(replacement[0], self.empty).attempt, replacement[0])
        self.assertEqual(self.calls, 2)

    def test_cancellation_after_mock_before_publication(self):
        ticket = self.issue()
        original_release = boundary._release_view

        def release(view):
            original_release(view)
            self.assertTrue(self.owner.cancel(ticket))

        with patch.object(boundary, "_release_view", side_effect=release) as cleanup:
            self.refusal("ATTEMPT_CANCELLED", self.dispatch, ticket, self.empty)
        cleanup.assert_called_once()
        self.assertEqual(self.calls, 1)

    def test_mock_adapter_and_foreign_source_failures_are_sanitized(self):
        original = boundary.adapt_paddleocr_result
        failure = Mock(side_effect=RuntimeError("private mock message"))
        with patch.object(boundary, "adapt_paddleocr_result") as adapter:
            self.refusal("MOCK_EXECUTION_FAILED", self.dispatch, self.issue(), failure)
            malformed = Mock(return_value=({"rec_texts": ("A",)},))
            self.refusal("MOCK_RESULT_MALFORMED", self.dispatch, self.issue(), malformed)
        failure.assert_called_once()
        malformed.assert_called_once()
        adapter.assert_not_called()
        with patch.object(boundary, "adapt_paddleocr_result", side_effect=ValueError("private adapter message")) as adapter:
            self.refusal("ADAPTATION_FAILED", self.dispatch, self.issue(), self.empty)
        adapter.assert_called_once()

        def foreign(*args, **kwargs):
            kwargs["image_id"] = "foreign"
            return original(*args, **kwargs)

        with patch.object(boundary, "adapt_paddleocr_result", side_effect=foreign) as adapter:
            self.refusal("ADAPTED_SOURCE_MISMATCH", self.dispatch, self.issue(), self.empty)
        adapter.assert_called_once()

    def test_cleanup_failure_suppresses_publication_and_disables_owner(self):
        ticket = self.issue()

        def fail_after_release(view):
            view.release()
            raise RuntimeError("private cleanup diagnostic")

        with patch.object(boundary, "_release_view", side_effect=fail_after_release) as cleanup:
            self.refusal("CLEANUP_FAILED", self.dispatch, ticket, self.empty)
        cleanup.assert_called_once()
        self.assertEqual(self.calls, 1)
        self.refusal("CLEANUP_FAILED", self.issue)
        self.assertFalse(self.owner.cancel(ticket))

    def test_call_path_uses_no_file_network_native_provider_or_downstream_service(self):
        encoded = _fixture("A")
        ticket = self.issue()
        stop = AssertionError("Unexpected external dispatch")
        with (
            patch("builtins.open", side_effect=stop) as file_open,
            patch("io.open", side_effect=stop) as io_open,
            patch("socket.socket", side_effect=stop) as socket_open,
            patch("pipeline.ocr_adapter._image_sha256", side_effect=stop) as path_hash,
            patch("builtins.__import__", side_effect=stop) as dynamic_import,
        ):
            witness = self.dispatch(ticket, self.empty, encoded=encoded)
        self.assertEqual(witness.source.tokens, ())
        for operation in (file_open, io_open, socket_open, dynamic_import, path_hash):
            operation.assert_not_called()
        self.assertEqual(self.calls, 1)

"""Generated-only D01 server for the approved S04 Draft 02 FIXTURE lane.

Importing this module opens no sockets and starts no workers. The supervised
entry point is for separately authorized runs with a trusted local controller.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
from hmac import compare_digest
import json
from pathlib import Path
import re
import struct
from threading import Lock
from time import monotonic_ns
import zlib


_ROOT = Path(__file__).resolve().parent
_CANONICAL = _ROOT.parent / "fixtures" / "receipt_presentation_v1" / "v1"
_VECTOR_SHA = "f51bcaa5def45be131403c1394d4dc92a69184d93bb69a075df3df8cd8750d21"
_CANONICAL_SHA = "4b1bcd3445d82852c7f4c3beb5f0e07f39853497e92713b81a063dcdf5350ee9"
_ASSET_SHA = "c06ed10f6d50b82122c1549e5c6048f67db576c5a5ecc70a1a4a58dd069a313e"

ROUTE = b"/s04/v1/fixture-presentation"
_REQUEST_LINE = b"POST " + ROUTE + b" HTTP/1.1"
_LINE_CAP = 512
_HEADER_CAP = 4096
_FIELD_CAP = 24
_REQUEST_CAP = 32768
_RESPONSE_CAP = 16384
_IO_CHUNK = 1024
_CONNECTIONS = 2
_RECORD_CAP = 32
_INGRESS_NS = 2_000_000_000
_OPERATION_NS = 4_500_000_000
_RUN_NS = 60_000_000_000
_JOIN_SECONDS = 0.250
_POLL_NS = 10_000_000
_ID = re.compile(rb"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
_TOKEN = re.compile(rb"[0-9a-f]{64}")
_DECIMAL = re.compile(rb"0|[1-9][0-9]*")
_HEADER = re.compile(rb"([A-Za-z0-9!#$%&'*+.^_\x60|~-]+): ([!-~](?:[ -~]*[!-~])?)")
_REQUIRED = frozenset({
    b"host", b"content-length", b"content-type", b"connection",
    b"x-pantryproof-test-version", b"x-pantryproof-test-profile",
    b"x-pantryproof-request-id", b"x-pantryproof-image-id", b"authorization",
})
_STATUS = {
    200: b"OK", 400: b"Bad Request", 403: b"Forbidden", 409: b"Conflict",
    413: b"Content Too Large", 415: b"Unsupported Media Type",
    500: b"Internal Server Error", 503: b"Service Unavailable",
}


class Refusal(Exception):
    """Fixed numeric refusal, or None for an unsafe/incomplete wire boundary."""

    def __init__(self, status: int | None):
        self.status = status
        super().__init__(status)


class InputError(Exception):
    """A pinned launch input or test configuration did not verify."""


def _sha(raw):
    return sha256(raw).hexdigest()


def _pinned_read(path, maximum, digest, length=None):
    try:
        with path.open("rb") as handle:
            raw = handle.read(maximum + 1)
        if len(raw) > maximum or (length is not None and len(raw) != length):
            raise InputError("Pinned input length mismatch.")
        if _sha(raw) != digest.lower():
            raise InputError("Pinned input identity mismatch.")
        return raw
    except OSError:
        raise InputError("Pinned input unavailable.") from None


@dataclass(frozen=True, slots=True, repr=False)
class Image:
    name: str
    encoded: bytes
    adler32: int
    rgb_sha256: str


def _png_rgb(raw):
    """Decode the pinned IHDR/IDAT/IEND RGB8, filter-zero representation."""
    if len(raw) > _REQUEST_CAP:
        raise Refusal(413)
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise Refusal(400)
    offset = 8
    for kind in (b"IHDR", b"IDAT", b"IEND"):
        if len(raw) - offset < 12:
            raise Refusal(400)
        size, actual_kind = struct.unpack_from(">I4s", raw, offset)
        end = offset + 8 + size
        if actual_kind != kind or end + 4 > len(raw):
            raise Refusal(400)
        data = raw[offset + 8:end]
        if zlib.crc32(raw[offset + 4:end]) != struct.unpack_from(">I", raw, end)[0]:
            raise Refusal(400)
        offset = end + 4
        if kind == b"IHDR":
            if data != struct.pack(">IIBBBBB", 128, 96, 8, 2, 0, 0, 0):
                raise Refusal(400)
        elif kind == b"IDAT":
            compressed = data
        elif size or offset != len(raw):
            raise Refusal(400)
    if len(compressed) < 6 or compressed[:2] != b"\x78\x01":
        raise Refusal(400)
    try:
        stream = zlib.decompressobj()
        pixels = stream.decompress(compressed, 36961)
    except zlib.error:
        raise Refusal(400) from None
    if len(pixels) > 36960 or stream.unconsumed_tail:
        raise Refusal(413)
    if (len(pixels) != 36960 or not stream.eof or stream.unused_data or
            zlib.adler32(pixels) != struct.unpack_from(">I", compressed, len(compressed) - 4)[0]):
        raise Refusal(400)
    rgb = bytearray(36864)
    for row in range(96):
        start = row * 385
        if pixels[start] != 0:
            raise Refusal(400)
        rgb[row * 384:(row + 1) * 384] = pixels[start + 1:start + 385]
    return _sha(rgb), zlib.adler32(pixels)


def _load_images():
    assets = _ROOT / "assets"
    manifest = json.loads(_pinned_read(assets / "s04-generated-image-manifest.json", 4096, _ASSET_SHA))
    result = []
    for row in manifest["images"]:
        data = _pinned_read(assets / row["file"], _REQUEST_CAP, row["pngSha256"], row["encodedBytes"])
        image = Image(row["id"], data, int(row["adler32"], 16), row["rgbSha256"].lower())
        try:
            if _png_rgb(data) != (image.rgb_sha256, image.adler32):
                raise InputError("Generated PNG decoded identity mismatch.")
        except Refusal:
            raise InputError("Generated PNG failed format validation.") from None
        result.append(image)
    if tuple(item.name for item in result) != ("G1", "G2"):
        raise InputError("Generated inputs do not match the approved pair.")
    return tuple(result)


class Behavior(Enum):
    DELIVER = "deliver"
    WITHHOLD = "withhold"
    DISCONNECT = "disconnect"
    UNAVAILABLE = "unavailable"
    EXPANDED_FAILURE = "expanded-failure"


@dataclass(frozen=True, slots=True, repr=False)
class Plan:
    fixture: str
    request_id: bytes
    image_id: bytes
    behavior: Behavior = Behavior.DELIVER
    expanded_vector: str | None = None


def _load_fixture(plan):
    from pipeline.presentation_v1.conformance import (
        ConformanceViolation, decode_and_validate_presentation_v1,
    )

    catalogue = json.loads(_pinned_read(_ROOT / "vector_manifest.json", 32768, _VECTOR_SHA))
    canonical = json.loads(_pinned_read(_CANONICAL / "manifest.json", 32768, _CANONICAL_SHA))
    fixture = catalogue["fixtures"].get(plan.fixture)
    if fixture is None:
        raise InputError("Unknown frozen fixture.")
    if (plan.request_id != fixture["requestId"].encode("ascii") or
            plan.image_id != fixture["imageId"].encode("ascii")):
        raise InputError("Independent fixture context does not match the frozen envelope.")
    row = next((item for item in canonical["fixtures"] if item["path"] == fixture["path"]), None)
    if row is None or row["expectedResult"] != fixture["expectation"]:
        raise InputError("Frozen fixture manifest mismatch.")
    raw = _pinned_read(_CANONICAL / row["path"], 32768, row["sha256"], row["byteLength"])
    offset, size = fixture["offset"], fixture["length"]
    if not 0 <= offset < offset + size <= len(raw) or size > _RESPONSE_CAP:
        raise InputError("Frozen envelope bounds mismatch.")
    body = raw[offset:offset + size]
    if _sha(body) != fixture["sha256"].lower():
        raise InputError("Frozen envelope identity mismatch.")
    wire = json.loads(body)
    if (wire["requestId"].encode("ascii") != plan.request_id or
            wire["imageId"].encode("ascii") != plan.image_id or
            wire["source"]["type"] != "SYNTHETIC_FIXTURE" or
            wire["outcome"]["status"] != fixture["outcome"]):
        raise InputError("Frozen envelope binding mismatch.")
    try:
        decode_and_validate_presentation_v1(
            body, expected_request_id=plan.request_id.decode("ascii"),
            expected_image_id=plan.image_id.decode("ascii"), consumer_mode="FIXTURE",
        )
    except ConformanceViolation as exc:
        if (plan.fixture != "F09" or exc.code != "REJECT_CONTRADICTORY_FIELD_STATE" or
                exc.path != "$.receipt.itemRows[0].fields[2]"):
            raise InputError("Frozen envelope rejection mismatch.") from None
    else:
        if fixture["expectation"] != "ACCEPT":
            raise InputError("Frozen negative envelope was accepted.")
    return body


def _valid_plan(plan):
    if (type(plan) is not Plan or type(plan.fixture) is not str or
            type(plan.request_id) is not bytes or not _ID.fullmatch(plan.request_id) or
            type(plan.image_id) is not bytes or not _ID.fullmatch(plan.image_id) or
            type(plan.behavior) is not Behavior):
        raise InputError("Invalid trusted run plan.")
    if plan.fixture == "F09":
        if plan.expanded_vector != "B14" or plan.behavior is not Behavior.DELIVER:
            raise InputError("F09 requires explicit expanded B14 selection.")
    elif plan.behavior is Behavior.EXPANDED_FAILURE:
        if plan.expanded_vector != "B17":
            raise InputError("A simulated 500 requires explicit expanded B17 selection.")
    elif plan.expanded_vector is not None:
        raise InputError("Unsupported expanded vector.")


@dataclass(frozen=True, slots=True, repr=False)
class Request:
    request_id: bytes
    image_id: bytes
    body: bytes


class RequestReader:
    """Incremental bounded parsing of one request, with one surplus-byte probe."""

    def __init__(self, port: int, token: bytes):
        self._authority = b"10.0.2.2:" + str(port).encode("ascii")
        self._credential = b"Bearer " + token
        self._line = bytearray()
        self._start = None
        self._header_bytes = self._fields = 0
        self._headers = {}
        self._length = None
        self._request_id = self._image_id = None
        self._body = bytearray()
        self._terminal = False

    def read_size(self):
        if self._terminal:
            return 0
        if self._length is None:
            return _IO_CHUNK
        return min(_IO_CHUNK, self._length - len(self._body) + 1)

    def _parse_head(self, buffered_body_bytes):
        fields = self._headers
        length = fields.get(b"content-length", b"")
        if (not _DECIMAL.fullmatch(length) or
                any(name in fields for name in (b"transfer-encoding", b"expect", b"trailer"))):
            raise Refusal(None)
        if len(length) <= 5 and buffered_body_bytes > int(length):
            raise Refusal(None)
        extra = fields.keys() - _REQUIRED
        if self._start != _REQUEST_LINE or _REQUIRED - fields.keys() or extra - {b"content-encoding"}:
            raise Refusal(400)
        request_id, image_id = fields[b"x-pantryproof-request-id"], fields[b"x-pantryproof-image-id"]
        if (fields[b"connection"] != b"close" or fields[b"x-pantryproof-test-version"] != b"1" or
                not _ID.fullmatch(request_id) or not _ID.fullmatch(image_id)):
            raise Refusal(400)
        if (fields[b"host"] != self._authority or fields[b"x-pantryproof-test-profile"] != b"FIXTURE" or
                not compare_digest(fields[b"authorization"], self._credential)):
            raise Refusal(403)
        if len(length) > 5 or int(length) > _REQUEST_CAP:
            raise Refusal(413)
        if length == b"0":
            raise Refusal(400)
        if fields[b"content-type"] != b"image/png" or b"content-encoding" in fields:
            raise Refusal(415)
        self._length, self._request_id, self._image_id = int(length), request_id, image_id
        self._headers.clear()
        self._credential = b""

    def _finish_line(self, line, buffered_body_bytes):
        if not line.endswith(b"\r\n"):
            raise Refusal(None)
        value = line[:-2]
        if self._start is None:
            if not value or not all(32 <= b <= 126 for b in value):
                raise Refusal(None)
            self._start = value
        elif not value:
            self._parse_head(buffered_body_bytes)
        else:
            self._fields += 1
            match = _HEADER.fullmatch(value)
            if self._fields > _FIELD_CAP or match is None:
                raise Refusal(None)
            name, value = match.groups()
            name = name.lower()
            if name in self._headers:
                raise Refusal(None)
            self._headers[name] = value

    def feed(self, data: bytes):
        if type(data) is not bytes or not 0 < len(data) <= self.read_size():
            raise Refusal(None)
        try:
            pos = 0
            while self._length is None and pos < len(data):
                lf = data.find(b"\n", pos)
                end = len(data) if lf == -1 else lf + 1
                count = end - pos
                if len(self._line) + count > _LINE_CAP:
                    raise Refusal(None)
                if self._start is not None:
                    self._header_bytes += count
                    if self._header_bytes > _HEADER_CAP:
                        raise Refusal(None)
                self._line.extend(data[pos:end])
                pos = end
                if lf != -1:
                    line = bytes(self._line)
                    self._line.clear()
                    self._finish_line(line, len(data) - pos)
            if self._length is None:
                return None
            if len(data) - pos > self._length - len(self._body):
                raise Refusal(None)
            self._body.extend(data[pos:])
            if len(self._body) == self._length:
                self._terminal = True
                result = Request(self._request_id, self._image_id, bytes(self._body))
                self._body.clear()
                return result
            return None
        except Refusal:
            self._terminal = True
            self._credential = b""
            self._headers.clear()
            self._line.clear()
            self._body.clear()
            raise


@dataclass(frozen=True, slots=True, eq=False, repr=False)
class Admission:
    expires: int


class Run:
    """One fixed-ID plan and an in-memory ledger scoped to this invocation."""

    def __init__(self, port, token, plan, started, *, clock=monotonic_ns):
        _valid_plan(plan)
        if type(port) is not int or not 1 <= port <= 65535 or type(token) is not bytes or not _TOKEN.fullmatch(token):
            raise InputError("Invalid run authority.")
        self.port = port
        self._token = token
        self.plan = plan
        self.expires = started + _RUN_NS
        self._clock = clock
        self._body = _load_fixture(plan)
        self._images = _load_images()
        self._lock = Lock()
        self._records = {}
        self.active = None
        self.closed = False

    def reader(self):
        if self.closed or self._clock() >= self.expires:
            raise Refusal(None)
        return RequestReader(self.port, self._token)

    def admit(self, request, ingress_expires):
        if self.closed or self._clock() >= min(ingress_expires, self.expires):
            raise Refusal(None)
        if type(request) is not Request or type(request.body) is not bytes:
            raise Refusal(400)
        if len(request.body) > _REQUEST_CAP:
            raise Refusal(413)
        if (type(request.request_id) is not bytes or not _ID.fullmatch(request.request_id) or
                type(request.image_id) is not bytes or not _ID.fullmatch(request.image_id)):
            raise Refusal(400)
        image = next((entry for entry in self._images if request.body == entry.encoded), None)
        if image is None:
            raise Refusal(415)
        if _png_rgb(request.body) != (image.rgb_sha256, image.adler32):
            raise Refusal(400)
        with self._lock:
            now = self._clock()
            if self.closed or now >= min(ingress_expires, self.expires):
                raise Refusal(None)
            if request.request_id in self._records:
                raise Refusal(409)
            if request.request_id != self.plan.request_id or request.image_id != self.plan.image_id:
                raise Refusal(400)
            # Draft 02 has no independently approved G2-positive static context.
            if image.name != "G1":
                raise Refusal(403)
            if self.active is not None or len(self._records) >= _RECORD_CAP:
                raise Refusal(503)
            self._records[request.request_id] = (request.image_id, image.name)
            self.active = Admission(min(self.expires, now + _OPERATION_NS))
            return self.active

    def reply(self, admission):
        with self._lock:
            if (self.closed or admission is not self.active or
                    self._clock() >= admission.expires):
                raise Refusal(None)
            if self.plan.behavior is Behavior.UNAVAILABLE:
                return refusal_bytes(503)
            if self.plan.behavior is Behavior.EXPANDED_FAILURE:
                return refusal_bytes(500)
            if self.plan.behavior is Behavior.DISCONNECT:
                raise Refusal(None)
            return _success_bytes(self.plan, self._body)

    def complete(self, admission):
        with self._lock:
            if self.active is admission:
                self.active = None

    def close(self):
        with self._lock:
            self.closed = True
            self.active = None
            self._records.clear()
            self._token = self._body = b""
            self._images = ()


def _status_line(status):
    return b"HTTP/1.1 " + str(status).encode("ascii") + b" " + _STATUS[status] + b"\r\n"


def refusal_bytes(status):
    if status not in _STATUS or status == 200:
        raise InputError("Unknown refusal status.")
    return _status_line(status) + b"Content-Length: 0\r\nConnection: close\r\n\r\n"


def _success_bytes(plan, body):
    if not 0 < len(body) <= _RESPONSE_CAP:
        raise Refusal(None)
    return (_status_line(200) + b"Connection: close\r\nContent-Length: " +
            str(len(body)).encode("ascii") + b"\r\nContent-Type: application/json\r\n"
            b"X-PantryProof-Test-Version: 1\r\nX-PantryProof-Test-Profile: FIXTURE\r\n"
            b"X-PantryProof-Request-Id: " + plan.request_id +
            b"\r\nX-PantryProof-Image-Id: " + plan.image_id + b"\r\n\r\n" + body)


@dataclass(slots=True, repr=False)
class _Connection:
    generation: int
    sock: object
    reader: RequestReader | None
    expires: int
    admission: Admission | None = None
    pending: bytes = b""
    written: int = 0


class _WatchRecord:
    """Fixed-size deadline handoff. No payloads, IDs or tokens are shared here.

    The writer publishes the complete record under a lock. Readers use a
    bounded acquire so a stalled or interrupted writer cannot trap the parent.
    """

    def __init__(self, context):
        self.words = context.RawArray("q", 9)
        self.lock = context.Lock()

    def write(self, generation, expiry, port, slots, active):
        record = [generation, expiry, port]
        for conn in slots:
            record.extend((0, 0) if conn is None else (conn.generation, conn.expires))
        record.extend((0, 0) if active is None else (active.generation, active.admission.expires))
        if not self.lock.acquire(timeout=_POLL_NS / 1e9):
            raise InputError("Deadline record unavailable.")
        try:
            self.words[:] = record
        finally:
            self.lock.release()

    def read(self):
        if not self.lock.acquire(timeout=_POLL_NS / 1e9):
            return None
        try:
            return tuple(self.words)
        finally:
            self.lock.release()


def _watch_valid(record, previous, now):
    if record == (0,) * 9:
        return previous in (None, (0,) * 9)
    run_id, expiry, port, *slots = record
    if run_id != 1 or not 1 <= port <= 65535 or now >= expiry:
        return False
    present = {}
    for gen, deadline in (slots[:2], slots[2:4]):
        if gen == 0 and deadline == 0:
            continue
        if gen < 1 or gen in present or not 0 < deadline <= expiry or now >= deadline:
            return False
        present[gen] = deadline
    active, operation = slots[4:]
    if (active, operation) != (0, 0) and present.get(active) != operation:
        return False
    if previous and previous[0] != 0 and (run_id, expiry, port) != previous[:3]:
        return False
    if previous and previous[0]:
        old_active = previous[7]
        for index in (3, 5):
            old_gen, old_deadline = previous[index:index + 2]
            new_gen, new_deadline = record[index:index + 2]
            if (old_gen and new_gen and new_gen < old_gen) or (
                old_gen and old_gen == new_gen and old_deadline != new_deadline and
                (old_active == new_gen or active != new_gen)
            ):
                return False
    return True


def _serve(plan, token, watch, stop, release):
    import selectors
    import socket

    slots = [None] * _CONNECTIONS
    active = None
    next_generation = 0
    run = None
    registered = False
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    with listener, selectors.DefaultSelector() as selector:
        # S04 loopback is the only bind. The Android authority is independent
        # of the server bind address; the selected emulator supplies it.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.setblocking(False)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        run = Run(port, token, plan, monotonic_ns())
        listener.listen(_CONNECTIONS)
        run.expires = monotonic_ns() + _RUN_NS

        def publish():
            watch.write(1, run.expires, port, slots, active)

        def retire(conn):
            nonlocal active
            if conn is None:
                return
            selector.unregister(conn.sock)
            conn.sock.close()
            slots[slots.index(conn)] = None
            if active is conn:
                run.complete(conn.admission)
                active = None
            publish()

        def queue(conn, data):
            if stop.is_set() or monotonic_ns() >= conn.expires:
                retire(conn)
                return
            conn.reader = None
            conn.pending = data
            selector.modify(conn.sock, selectors.EVENT_WRITE, conn)

        def readable(conn):
            nonlocal active
            try:
                if conn.reader is None:
                    # A held operation only observes disconnect or surplus.
                    conn.sock.recv(1, socket.MSG_PEEK)
                    retire(conn)
                    return
                data = conn.sock.recv(conn.reader.read_size())
                if not data:
                    retire(conn)
                    return
                request = conn.reader.feed(data)
                if request is None:
                    return
                try:
                    conn.sock.recv(1, socket.MSG_PEEK)
                except BlockingIOError:
                    pass
                else:
                    retire(conn)
                    return
                conn.admission = run.admit(request, conn.expires)
                active = conn
                conn.expires = conn.admission.expires
                conn.reader = None
                # Publish the operation boundary before dispatch or writes.
                publish()
                if plan.behavior is not Behavior.WITHHOLD or release.is_set():
                    queue(conn, run.reply(conn.admission))
            except BlockingIOError:
                pass
            except Refusal as fault:
                if fault.status is None:
                    retire(conn)
                else:
                    queue(conn, refusal_bytes(fault.status))
            except OSError:
                retire(conn)

        def writable(conn):
            if stop.is_set() or monotonic_ns() >= conn.expires:
                retire(conn)
                return
            try:
                if conn.written == 0 and conn.admission is not None:
                    # Observe already buffered surplus before the first write.
                    try:
                        conn.sock.recv(1, socket.MSG_PEEK)
                    except BlockingIOError:
                        pass
                    else:
                        retire(conn)
                        return
                if stop.is_set() or monotonic_ns() >= conn.expires:
                    retire(conn)
                    return
                sent = conn.sock.send(conn.pending[conn.written:conn.written + _IO_CHUNK])
            except BlockingIOError:
                return
            except OSError:
                retire(conn)
                return
            conn.written += sent
            if sent == 0 or conn.written == len(conn.pending):
                retire(conn)

        try:
            publish()
            while not stop.is_set() and monotonic_ns() < run.expires:
                now = monotonic_ns()
                for conn in tuple(slots):
                    if conn is not None and now >= conn.expires:
                        retire(conn)
                if active is not None and active.reader is None and not active.pending and release.is_set():
                    try:
                        queue(active, run.reply(active.admission))
                    except Refusal:
                        retire(active)
                room = None in slots
                if room and not registered:
                    selector.register(listener, selectors.EVENT_READ, None)
                    registered = True
                elif not room and registered:
                    selector.unregister(listener)
                    registered = False
                cutoff = min([run.expires, *(conn.expires for conn in slots if conn is not None)])
                delay = max(0, min(_POLL_NS, cutoff - monotonic_ns())) / 1e9
                for key, mask in selector.select(delay):
                    if stop.is_set() or monotonic_ns() >= run.expires:
                        break
                    conn = key.data
                    if conn is None:
                        if None not in slots:
                            continue
                        try:
                            peer, address = listener.accept()
                        except BlockingIOError:
                            continue
                        try:
                            accepted = monotonic_ns()
                            if address[0] != "127.0.0.1":
                                peer.close()
                                continue
                            peer.setblocking(False)
                            next_generation += 1
                            conn = _Connection(next_generation, peer, run.reader(),
                                               min(run.expires, accepted + _INGRESS_NS))
                            slots[slots.index(None)] = conn
                            # The supervisor sees the cutoff before the first read.
                            publish()
                            selector.register(peer, selectors.EVENT_READ, conn)
                        except BaseException:
                            peer.close()
                            raise
                    elif monotonic_ns() >= conn.expires:
                        retire(conn)
                    elif mask & selectors.EVENT_READ:
                        readable(conn)
                    elif mask & selectors.EVENT_WRITE:
                        writable(conn)
        finally:
            for conn in slots:
                if conn is not None:
                    conn.sock.close()
            run.close()


def _worker(plan, token, watch, stop, release):
    try:
        _serve(plan, token, watch, stop, release)
    except BaseException:
        # Transport completion is observed by the controller, never inferred
        # from a traceback or logged child result.
        return


class SupervisedRun:
    """One process and a bounded off-path watchdog for a trusted controller."""

    def __init__(self, plan, startup_ns):
        import multiprocessing
        from secrets import token_hex
        from threading import Event, Thread

        self._token = token_hex(32).encode("ascii")
        self._port = None
        self._expires = None
        self._ready = Event()
        self._retired = Event()
        self._confirmed = False
        self._state_lock = Lock()
        context = multiprocessing.get_context("spawn")
        self._watch = _WatchRecord(context)
        self._stop = context.Event()
        self._release = context.Event()
        self._process = context.Process(
            target=_worker, name="s04-fixture-worker",
            args=(plan, self._token, self._watch, self._stop, self._release),
        )
        self._started = monotonic_ns()
        self._startup_cutoff = self._started + startup_ns
        self._thread = Thread(target=self._supervise, name="s04-run-watchdog", daemon=True)
        try:
            self._process.start()
            self._thread.start()
        except BaseException:
            self._stop.set()
            self._finish(force=True)
            self._ready.set()
            # The controller retains the handle if retirement is unconfirmed.
            if not self._confirmed:
                raise _LaunchUnconfirmed(self) from None
            raise InputError("S04 worker startup failed.") from None

    def _finish(self, *, force):
        try:
            process = self._process
            if process.pid is None:
                # A failed spawn can occur before multiprocessing records its
                # process object. An absent PID does not prove no child exists.
                self._confirmed = False
            else:
                if force and process.exitcode is None:
                    process.terminate()
                process.join(_JOIN_SECONDS)
                if process.exitcode is None:
                    process.kill()
                    process.join(_JOIN_SECONDS)
                self._confirmed = process.exitcode is not None
                if self._confirmed:
                    process.close()
        except BaseException:
            # Retain an unconfirmed handle and prevent a replacement run.
            self._confirmed = False
        finally:
            with self._state_lock:
                self._token = b""
                self._port = None
                self._expires = None
                self._retired.set()

    def _supervise(self):
        previous = None
        force = False
        try:
            while not self._stop.is_set() and self._process.exitcode is None:
                record = self._watch.read()
                now = monotonic_ns()
                if (record is None or not _watch_valid(record, previous, now) or
                        (record[0] == 0 and now >= self._startup_cutoff) or
                        (record[0] != 0 and not self._started <= record[1] - _RUN_NS <= now)):
                    force = True
                    break
                if record[0] and not self._ready.is_set():
                    if now >= self._startup_cutoff:
                        force = True
                        break
                    with self._state_lock:
                        self._port = record[2]
                        self._expires = record[1]
                        self._ready.set()
                previous = record
                if record[0]:
                    cutoff = min(x for x in (record[1], record[4], record[6], record[8]) if x)
                else:
                    cutoff = self._startup_cutoff
                delay = max(0, min(_POLL_NS, cutoff - monotonic_ns())) / 1e9
                self._stop.wait(delay)
        except BaseException:
            force = True
        finally:
            self._stop.set()
            self._finish(force=force)
            self._ready.set()

    def connection_info(self):
        """Out-of-band port and run token, only for the authorized controller."""
        remaining = max(0, self._startup_cutoff - monotonic_ns()) / 1e9
        if not self._ready.wait(remaining):
            raise InputError("S04 listener did not become ready.")
        with self._state_lock:
            if (self._retired.is_set() or self._stop.is_set() or
                    self._port is None or self._expires is None or
                    monotonic_ns() >= self._expires or not self._token):
                raise InputError("S04 run is unavailable.")
            return self._port, self._token

    def release_held_reply(self):
        with self._state_lock:
            if (not self._stop.is_set() and self._expires is not None and
                    monotonic_ns() < self._expires):
                self._release.set()

    def close(self):
        """Request retirement. True means owned worker exit was confirmed."""
        self._stop.set()
        self._retired.wait(2 * _JOIN_SECONDS + 4 * _POLL_NS / 1e9)
        return self._retired.is_set() and self._confirmed

    @property
    def retired(self):
        return self._retired.is_set() and self._confirmed


class _LaunchUnconfirmed(Exception):
    def __init__(self, run):
        self.run = run
        super().__init__("S04 worker retirement is unconfirmed.")


class Harness:
    """Test-only controller. No CLI or automatic run exists."""

    def __init__(self):
        self._run = None
        self._lock = Lock()

    def start(self, plan, *, startup_ns):
        """Requires a separately approved finite controller startup allowance."""
        _valid_plan(plan)
        if type(startup_ns) is not int or not 0 < startup_ns <= _RUN_NS:
            raise InputError("A bounded startup allowance is required.")
        with self._lock:
            if self._run is not None and not self._run.retired:
                raise InputError("The preceding S04 run has not retired.")
            try:
                self._run = SupervisedRun(plan, startup_ns)
            except _LaunchUnconfirmed as fault:
                self._run = fault.run
                raise InputError("S04 worker retirement is unconfirmed.") from None
            return self._run

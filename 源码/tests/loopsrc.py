"""Small loopback SRC simulator used by the B2 lidar tests.

The simulator deliberately speaks the same framed TCP protocol as the SDK in
``src_lidar.core``.  It is a test fixture, not a replacement for a real SRC:
it only implements the two read-only requests used by the capture client.
"""

from __future__ import annotations

import json
import math
import struct
import socketserver
import threading
from typing import Any


HEADER = struct.Struct("!BBHIH6s")
_BUCKET_CENTER = (1.6, -0.16)
_BUCKET_RADIUS = 0.6
_BASE_DATA_NSEC = 1_700_000_000_000_000_000
_SENSORS = (
    ("laser1", (0.0, 0.0, 0.0)),
    ("laser2", (0.32, 0.20, 0.0)),
)


def _beam(point: tuple[float, float], install: tuple[float, float, float]) -> dict[str, Any]:
    """Convert a body-frame point into one SDK 1009 polar beam."""
    x, y, yaw_deg = install
    yaw = math.radians(yaw_deg)
    dx, dy = point[0] - x, point[1] - y
    local_x = math.cos(yaw) * dx + math.sin(yaw) * dy
    local_y = -math.sin(yaw) * dx + math.cos(yaw) * dy
    return {
        "angle": math.degrees(math.atan2(local_y, local_x)),
        "dist": math.hypot(local_x, local_y),
        "rssi": 80,
        "valid": True,
    }


def _arc(install: tuple[float, float, float], *, empty: bool) -> list[dict[str, Any]]:
    """Return a contiguous visible arc, or a valid straight non-bucket scan."""
    ox, oy, _ = install
    if empty:
        # A line of valid points is useful for the negative path: it exercises
        # normal transport/normalisation without giving detector.py a circle.
        return [_beam((2.0, -0.9 + 1.8 * index / 30), install) for index in range(31)]

    cx, cy = _BUCKET_CENTER
    direction = math.atan2(oy - cy, ox - cx)
    points = []
    for index in range(31):
        angle = direction + math.radians(-55.0 + 110.0 * index / 30.0)
        points.append((cx + _BUCKET_RADIUS * math.cos(angle),
                       cy + _BUCKET_RADIUS * math.sin(angle)))
    return [_beam(point, install) for point in points]


def payload(frame: int = 1, empty: bool = False) -> dict[str, Any]:
    """Build a raw SRC 1009 data dictionary.

    ``frame`` affects only the synthetic sensor timestamp.  The two laser
    timestamps are intentionally close, as they would be in a real paired
    capture.  ``empty=True`` retains valid beams and installation metadata but
    replaces the barrel arc with a straight line.
    """
    if type(frame) is not int or frame < 1:
        raise ValueError("frame must be a positive integer")
    stamp = _BASE_DATA_NSEC + frame * 100_000_000
    lasers = []
    for index, (name, install) in enumerate(_SENSORS):
        x, y, yaw = install
        lasers.append({
            "beams": _arc(install, empty=empty),
            "device_info": {
                "device_name": name,
                "min_range": 0.001,
                "max_range": 40.0,
            },
            "header": {"data_nsec": str(stamp - index * 10_000_000)},
            "install_info": {"x": x, "y": y, "yaw": yaw, "upside": True},
            "use_forLoc": index == 0,
        })
    return {"lasers": lasers}


def _read_exact(stream, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        part = stream.read(size - len(data))
        if not part:
            return bytes(data)
        data.extend(part)
    return bytes(data)


class _RequestHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        stub=self.server.stub
        with stub._lock:
            stub.sessions+=1
            stub.open_sessions+=1
        try:
            self.serve_frames()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            # Windows may reset a socket while a test intentionally changes stations.
            return
        finally:
            with stub._lock:stub.open_sessions-=1

    def serve_frames(self) -> None:
        stub: LoopSRC = self.server.stub  # type: ignore[attr-defined]
        while True:
            raw_header = _read_exact(self.rfile, HEADER.size)
            if not raw_header:
                return
            if len(raw_header) != HEADER.size:
                return
            sync, version, sequence, body_size, api, _ = HEADER.unpack(raw_header)
            body = _read_exact(self.rfile, body_size)
            if len(body) != body_size:
                return
            if sync != 0x5A or version != 1:
                return

            stub.queries.append(api)
            if api == 1004:
                data: dict[str, Any] = {
                    "ret_code": 0, "x": 0.0, "y": 0.0, "angle": 0.0,
                    "confidence": 1.0,
                }
            elif api == 1009:
                with stub._lock:
                    stub._frame += 1
                    frame = stub._frame
                    if stub.freeze:
                        if stub._frozen_stamp is None:
                            stub._frozen_stamp = _BASE_DATA_NSEC + frame * 100_000_000
                        frozen_frame = max(1, (stub._frozen_stamp - _BASE_DATA_NSEC) // 100_000_000)
                        frame = int(frozen_frame)
                    else:
                        # Re-entering the frozen mode should capture the next
                        # live timestamp, rather than an old frozen one.
                        stub._frozen_stamp = None
                    empty = bool(stub.empty)
                data = payload(frame=frame, empty=empty)
                if stub.noise:
                    for scanner in data["lasers"]:
                        for i,beam in enumerate(scanner["beams"]):
                            beam["dist"]+=stub.noise if i%2 else -stub.noise
                if stub.freeze:
                    # payload() is deterministic; this branch documents the
                    # intended freeze contract and keeps both laser timestamps
                    # unchanged across requests.
                    pass
            else:
                data = {"ret_code": 1, "err_msg": f"unsupported API {api}"}

            encoded = json.dumps(data, separators=(",", ":"), allow_nan=False).encode("utf-8")
            response = HEADER.pack(0x5A, 1, sequence, len(encoded), api + 10000, b"\0" * 6)
            self.wfile.write(response + encoded)
            self.wfile.flush()


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, stub: "LoopSRC") -> None:
        super().__init__((stub.host, 0), _RequestHandler)
        self.stub = stub


class LoopSRC:
    """Context manager exposing an ephemeral loopback SRC endpoint.

    Attributes ``freeze`` and ``empty`` can be changed while the server is
    running.  ``freeze`` keeps the 1009 ``data_nsec`` values fixed after the
    first frame; ``empty`` switches to valid non-barrel points.
    """

    def __init__(self, *, freeze: bool = False, empty: bool = False, host: str = "127.0.0.1") -> None:
        if host not in ("127.0.0.1","127.0.0.2","127.0.0.3"): raise ValueError("loopback only")
        self.host = host
        self.queries = []
        self.sessions=self.open_sessions=0
        self.freeze = bool(freeze)
        self.empty = bool(empty)
        self.noise = 0.0
        self.port = 0
        self._frame = 0
        self._frozen_stamp: int | None = None
        self._lock = threading.Lock()
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> "LoopSRC":
        if self._server is not None:
            raise RuntimeError("LoopSRC is already running")
        server = _Server(self)
        self._server = server
        self.port = server.server_address[1]
        self._thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02},
            name="LoopSRC", daemon=True,
        )
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> None:
        server, thread = self._server, self._thread
        self._server = self._thread = None
        if server is None:
            return
        server.shutdown()
        server.server_close()
        if thread is not None:
            thread.join(2.0)
        self.port = 0

    def payload(self, frame: int = 1, empty: bool | None = None) -> dict[str, Any]:
        """Convenience wrapper using the fixture's current ``empty`` setting."""
        return payload(frame=frame, empty=self.empty if empty is None else empty)

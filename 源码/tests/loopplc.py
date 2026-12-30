"""Small, deterministic Modbus-TCP holding-register stub for local tests.

The stub intentionally implements only the operations used by the B2 PLC
client: read holding registers (FC03), write one register (FC06), and write
multiple registers (FC16).  It binds to loopback and an ephemeral port so a
test cannot accidentally talk to a plant PLC.
"""

from __future__ import annotations

import socket
import struct
import threading
from typing import Mapping


class LoopPLC:
    """A local Modbus-TCP server backed by a dictionary of holding registers.

    ``regs`` uses Modbus's zero-based register addresses.  Values that have
    not been written are read as zero.  ``requests`` and ``writes`` are useful
    for assertions and are safe to inspect while the server is serving a
    request.

    If ``delay_at`` is set, a write whose address range contains that address
    updates the registers and the audit lists, then waits for ``release`` for
    at most three seconds before sending its response.  ``entered`` is set as
    soon as that wait begins.  Closing the context releases the wait too.
    """

    _MAX_GATE_SECONDS = 3.0

    def __init__(
        self,
        regs: Mapping[int, int] | None = None,
        *,
        delay_at: int | None = None,
    ) -> None:
        if regs is not None and not isinstance(regs, Mapping):
            raise TypeError("regs must be a mapping of register addresses to values")
        if delay_at is not None:
            if isinstance(delay_at, bool) or not isinstance(delay_at, int):
                raise TypeError("delay_at must be an int or None")
            if not 0 <= delay_at <= 0xFFFF:
                raise ValueError("delay_at must be a valid Modbus address")

        self.host = "127.0.0.1"
        self.port = 0
        self.regs: dict[int, int] = {
            self._address(key): self._value(value) for key, value in (regs or {}).items()
        }
        self.delay_at = delay_at
        self.entered = threading.Event()
        self.release = threading.Event()
        self.writes: list[tuple[int, list[int]]] = []
        self.requests: list[tuple[int, int, int]] = []

        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._server: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._connections: set[socket.socket] = set()
        self._connection_threads: set[threading.Thread] = set()

    @staticmethod
    def _address(value: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError("register addresses must be integers")
        if not 0 <= value <= 0xFFFF:
            raise ValueError("register addresses must be in 0..65535")
        return value

    @staticmethod
    def _value(value: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError("register values must be integers")
        if not 0 <= value <= 0xFFFF:
            raise ValueError("register values must be in 0..65535")
        return value

    def __enter__(self) -> "LoopPLC":
        if self._server is not None:
            raise RuntimeError("LoopPLC is already running")
        self._stop.clear()
        self.entered.clear()
        self.release.clear()
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((self.host, 0))
        server.listen(16)
        server.settimeout(0.2)
        self._server = server
        self.port = server.getsockname()[1]
        self._accept_thread = threading.Thread(
            target=self._accept_loop, name="LoopPLC-accept", daemon=True
        )
        self._accept_thread.start()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def close(self) -> None:
        """Stop serving and close all accepted connections.

        This method is idempotent so a test can use it in a ``finally`` block
        as well as through the context-manager protocol.
        """

        server = self._server
        if server is None:
            return
        self._stop.set()
        # Wake a request currently waiting on the optional write gate.
        self.release.set()
        self._server = None
        try:
            server.close()
        except OSError:
            pass

        with self._lock:
            connections = list(self._connections)
            connection_threads = list(self._connection_threads)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                connection.close()
            except OSError:
                pass

        accept_thread = self._accept_thread
        if accept_thread is not None and accept_thread is not threading.current_thread():
            accept_thread.join(timeout=1.0)
        for thread in connection_threads:
            if thread is not threading.current_thread():
                thread.join(timeout=self._MAX_GATE_SECONDS + 0.5)
        self._accept_thread = None
        self._connection_threads.clear()
        self._connections.clear()
        self.port = 0

    def _accept_loop(self) -> None:
        server = self._server
        if server is None:
            return
        while not self._stop.is_set():
            try:
                connection, _peer = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            connection.settimeout(0.2)
            with self._lock:
                self._connections.add(connection)
            thread = threading.Thread(
                target=self._connection_loop,
                args=(connection,),
                name="LoopPLC-client",
                daemon=True,
            )
            with self._lock:
                self._connection_threads.add(thread)
            thread.start()

    def _connection_loop(self, connection: socket.socket) -> None:
        try:
            while not self._stop.is_set():
                header = self._recv_exact(connection, 6)
                if header is None:
                    return
                transaction, protocol, length = struct.unpack(">HHH", header)
                # Modbus TCP's largest legal FC03 response has a 253-byte
                # PDU, hence a 254-byte MBAP ``length`` (unit id included).
                if protocol != 0 or length < 2 or length > 254:
                    return
                body = self._recv_exact(connection, length)
                if body is None:
                    return
                unit_id, pdu = body[0], body[1:]
                response = self._handle_request(pdu)
                if response is None:
                    return
                frame = struct.pack(">HHHB", transaction, 0, len(response) + 1, unit_id)
                connection.sendall(frame + response)
        except (ConnectionError, OSError, struct.error):
            return
        finally:
            with self._lock:
                self._connections.discard(connection)
                self._connection_threads.discard(threading.current_thread())
            try:
                connection.close()
            except OSError:
                pass

    @staticmethod
    def _recv_exact(connection: socket.socket, size: int) -> bytes | None:
        result = bytearray()
        while len(result) < size:
            try:
                chunk = connection.recv(size - len(result))
            except socket.timeout:
                continue
            if not chunk:
                return None
            result.extend(chunk)
        return bytes(result)

    def _record_request(self, function: int, address: int, count: int) -> None:
        with self._lock:
            self.requests.append((function, address, count))

    def _handle_request(self, pdu: bytes) -> bytes | None:
        if not pdu:
            return None
        function = pdu[0]
        try:
            if function == 3:
                if len(pdu) != 5:
                    return self._exception(function, 3)
                address, count = struct.unpack(">HH", pdu[1:])
                if not 1 <= count <= 125 or address + count > 0x10000:
                    return self._exception(function, 3 if count == 0 or count > 125 else 2)
                self._record_request(function, address, count)
                with self._lock:
                    values = [self.regs.get(address + offset, 0) & 0xFFFF for offset in range(count)]
                return bytes((function, count * 2)) + struct.pack(">" + "H" * count, *values)

            if function == 6:
                if len(pdu) != 5:
                    return self._exception(function, 3)
                address, value = struct.unpack(">HH", pdu[1:])
                self._record_request(function, address, 1)
                self._write(address, [value])
                self._gate_if_needed(address, 1)
                return pdu

            if function == 16:
                if len(pdu) < 6:
                    return self._exception(function, 3)
                address, count, byte_count = struct.unpack(">HHB", pdu[1:6])
                if not 1 <= count <= 123 or byte_count != count * 2 or len(pdu) != 6 + byte_count:
                    return self._exception(function, 3)
                if address + count > 0x10000:
                    return self._exception(function, 2)
                values = list(struct.unpack(">" + "H" * count, pdu[6:]))
                self._record_request(function, address, count)
                self._write(address, values)
                self._gate_if_needed(address, count)
                return struct.pack(">BHH", function, address, count)

            return self._exception(function, 1)
        except (struct.error, ValueError):
            return self._exception(function, 3)

    @staticmethod
    def _exception(function: int, code: int) -> bytes:
        return bytes((function | 0x80, code))

    def _write(self, address: int, values: list[int]) -> None:
        with self._lock:
            for offset, value in enumerate(values):
                self.regs[address + offset] = value
            self.writes.append((address, list(values)))

    def _gate_if_needed(self, address: int, count: int) -> None:
        if self.delay_at is None or not address <= self.delay_at < address + count:
            return
        self.entered.set()
        self.release.wait(self._MAX_GATE_SECONDS)


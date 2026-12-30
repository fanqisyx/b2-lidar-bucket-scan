"""Unit tests for the loopback-only Modbus TCP test fixture."""

from __future__ import annotations

import socket
import struct
import threading
import unittest

from loopplc import LoopPLC


def _request(connection: socket.socket, transaction: int, pdu: bytes) -> bytes:
    connection.sendall(struct.pack(">HHHB", transaction, 0, len(pdu) + 1, 1) + pdu)
    header = _recv_exact(connection, 6)
    _transaction, _protocol, length = struct.unpack(">HHH", header)
    body = _recv_exact(connection, length)
    return body[1:]


def _recv_exact(connection: socket.socket, size: int) -> bytes:
    result = bytearray()
    while len(result) < size:
        result.extend(connection.recv(size - len(result)))
    return bytes(result)


class LoopPLCReadTests(unittest.TestCase):
    def test_read_holding_registers_and_multiple_requests_on_one_connection(self) -> None:
        with LoopPLC({10: 0x1234, 11: 0xABCD}) as plc:
            self.assertEqual(plc.host, "127.0.0.1")
            self.assertGreater(plc.port, 0)
            with socket.create_connection((plc.host, plc.port), timeout=1.0) as connection:
                response = _request(connection, 1, struct.pack(">BHH", 3, 10, 2))
                self.assertEqual(response, b"\x03\x04\x12\x34\xab\xcd")
                response = _request(connection, 2, struct.pack(">BHH", 3, 12, 1))
                self.assertEqual(response, b"\x03\x02\x00\x00")
            self.assertEqual(plc.requests, [(3, 10, 2), (3, 12, 1)])
            self.assertEqual(plc.writes, [])


class LoopPLCWriteTests(unittest.TestCase):
    def test_single_and_multiple_register_writes(self) -> None:
        with LoopPLC() as plc:
            with socket.create_connection((plc.host, plc.port), timeout=1.0) as connection:
                single = _request(connection, 3, struct.pack(">BHH", 6, 20, 0x4321))
                self.assertEqual(single, b"\x06\x00\x14\x43\x21")
                multi = _request(
                    connection,
                    4,
                    b"\x10" + struct.pack(">HHBHH", 21, 2, 4, 0x1111, 0x2222),
                )
                self.assertEqual(multi, b"\x10\x00\x15\x00\x02")
            self.assertEqual(plc.regs[20], 0x4321)
            self.assertEqual(plc.regs[21], 0x1111)
            self.assertEqual(plc.regs[22], 0x2222)
            self.assertEqual(plc.writes, [(20, [0x4321]), (21, [0x1111, 0x2222])])
            self.assertEqual(plc.requests, [(6, 20, 1), (16, 21, 2)])

    def test_write_gate_holds_then_releases_response(self) -> None:
        with LoopPLC(delay_at=30) as plc:
            with socket.create_connection((plc.host, plc.port), timeout=1.0) as connection:
                connection.settimeout(0.2)
                frame = struct.pack(">HHHB", 5, 0, 6, 1) + struct.pack(">BHH", 6, 30, 0xCAFE)
                connection.sendall(frame)
                self.assertTrue(plc.entered.wait(1.0))
                self.assertEqual(plc.regs[30], 0xCAFE)
                with self.assertRaises(socket.timeout):
                    connection.recv(1)
                plc.release.set()
                response = _recv_exact(connection, 6)
                _transaction, _protocol, length = struct.unpack(">HHH", response)
                self.assertEqual(_recv_exact(connection, length)[1:], b"\x06\x00\x1e\xca\xfe")
            self.assertEqual(plc.writes, [(30, [0xCAFE])])

    def test_gate_is_released_when_context_closes(self) -> None:
        plc = LoopPLC(delay_at=31)
        plc.__enter__()
        try:
            connection = socket.create_connection((plc.host, plc.port), timeout=1.0)
            connection.settimeout(1.0)
            connection.sendall(struct.pack(">HHHB", 6, 0, 6, 1) + struct.pack(">BHH", 6, 31, 1))
            self.assertTrue(plc.entered.wait(1.0))
            closer = threading.Thread(target=plc.close)
            closer.start()
            closer.join(1.0)
            self.assertFalse(closer.is_alive())
            connection.close()
        finally:
            plc.close()


if __name__ == "__main__":
    unittest.main()

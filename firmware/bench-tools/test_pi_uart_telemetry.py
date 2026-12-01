import io
import unittest
from pathlib import Path
from zlib import crc32

from pi_uart_telemetry import (
    MAX_FRAME,
    RETIRED_SESSIONS,
    STALE_NS,
    Connection,
    DecodeError,
    Heap,
    LineFramer,
    MemoryState,
    SensorState,
    State,
    decode_frame,
)

GOLDEN = Path(__file__).with_name("telemetry_golden.txt").read_bytes().splitlines(keepends=True)
BASE = GOLDEN[0].split(b"*")[0].split(b"|")


def signed(payload: bytes) -> bytes:
    return payload + b"*%08x\n" % crc32(payload)


def mutate(**updates: bytes) -> bytes:
    fields = BASE.copy()
    positions = {
        "version": 1, "firmware": 2, "session": 3, "seq": 4, "uptime": 5, "type": 6,
        "free": 7, "minimum": 8, "largest": 9, "ext_state": 10, "ext_free": 11,
        "ext_min": 12, "ext_largest": 13, "load": 14, "turbidity": 15,
    }
    for name, value in updates.items():
        fields[positions[name]] = value
    return signed(b"|".join(fields))


class DecoderTests(unittest.TestCase):
    def test_shared_golden_vectors_and_crc_standard(self):
        self.assertEqual(crc32(b"123456789"), 0xCBF43926)
        current, absent, disabled, maximum = [decode_frame(frame) for frame in GOLDEN]
        self.assertEqual(current.firmware_version, "0.2.0-bench")
        self.assertEqual(current.protocol_version, 2)
        self.assertEqual(current.message_type, "HB")
        self.assertEqual(current.session, "00112233445566778899aabbccddeeff")
        self.assertEqual((current.sequence, current.uptime_ms), (42, 210072))
        self.assertEqual(current.internal, Heap(320000, 300000, 260000))
        self.assertEqual(current.external, Heap(8388500, 8380000, 8300000))
        self.assertEqual(current.external_state, MemoryState.AVAILABLE)
        self.assertEqual(absent.external_state, MemoryState.UNAVAILABLE)
        self.assertIsNone(absent.external)
        self.assertEqual(absent.sensors.turbidity, SensorState.UNSUPPORTED)
        self.assertEqual(absent.sensors.water_temperature, SensorState.FAULT)
        self.assertEqual(absent.sensors.load, SensorState.NOT_CONNECTED)
        self.assertEqual(disabled.external_state, MemoryState.DISABLED)
        self.assertIsNone(disabled.external)
        self.assertEqual(disabled.internal, Heap(0, 0, 0))
        self.assertEqual((maximum.sequence, maximum.uptime_ms), (2**32 - 1, 2**63 - 1))
        self.assertEqual(maximum.external, Heap(2**32 - 1, 2**32 - 1, 2**32 - 1))

    def test_crlf_is_transport_compatible(self):
        self.assertEqual(decode_frame(GOLDEN[0]), decode_frame(GOLDEN[0][:-1] + b"\r\n"))

    def test_crc_rejects_mutated_payload(self):
        with self.assertRaisesRegex(DecodeError, "^crc_mismatch$"):
            decode_frame(GOLDEN[0].replace(b"210072", b"210073"))

    def test_legacy_unsupported_and_boot_noise(self):
        cases = (
            (b"BRAVION_HB v=1 seq=0 uptime_ms=72 heap_free=123\n", "legacy_v1"),
            (mutate(version=b"3"), "unsupported_version"),
            (b"ESP-ROM:esp32s3\n", "unrecognized_prefix"),
        )
        for wire, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(DecodeError, f"^{reason}$"):
                decode_frame(wire)

    def test_malformed_checksum_and_lengths(self):
        cases = (
            (GOLDEN[0][:-1], "missing_terminator"),
            (b"X" * MAX_FRAME + b"\n", "oversized"),
            (b"|".join(BASE) + b"*0000000g\n", "checksum_format"),
            (signed(b"BRAVION_TLM|2"), "field_count"),
        )
        for wire, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(DecodeError, f"^{reason}$"):
                decode_frame(wire)

    def test_canonical_header_and_ranges(self):
        for fields in (
            {"firmware": b"00.2.0-bench"}, {"session": b"F" * 32}, {"type": b"SET"},
            {"seq": b"01"}, {"seq": b"4294967296"}, {"uptime": b"9223372036854775808"},
            {"free": b"-1"}, {"load": b"\xff"},
        ):
            with self.subTest(fields=fields), self.assertRaises(DecodeError):
                decode_frame(mutate(**fields))

    def test_availability_cannot_become_numeric_zero(self):
        for fields in ({"load": b"0"}, {"ext_state": b"U", "ext_free": b"0", "ext_min": b"0", "ext_largest": b"0"},
                       {"ext_state": b"A", "ext_free": b"-"}, {"minimum": b"320001"}, {"largest": b"320001"}):
            with self.subTest(fields=fields), self.assertRaises(DecodeError):
                decode_frame(mutate(**fields))


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_000
        self.connection = Connection(lambda: self.now)

    def kinds(self, data):
        return [event.kind for event in self.connection.feed(data)]

    def test_partial_and_multiple_frames(self):
        self.assertEqual(self.connection.connect().state, State.WAITING)
        self.assertEqual(self.kinds(GOLDEN[0][:25]), [])
        more = mutate(seq=b"43", uptime=b"215072")
        self.assertEqual(self.kinds(GOLDEN[0][25:] + more), ["first", "in_order"])
        self.assertEqual(self.connection.current().sequence, 43)

    def test_oversized_input_resynchronizes(self):
        self.connection.connect()
        chunks = io.BytesIO(b"x" * 100_000 + b"\n")
        while chunk := chunks.read(512):
            kinds = self.kinds(chunk)
        self.assertEqual(kinds, ["oversized"])
        self.assertEqual(self.kinds(GOLDEN[0]), ["first"])
        framer = LineFramer()
        self.assertEqual(list(framer.feed(b"x" * (MAX_FRAME - 1))), [])
        self.assertEqual(len(framer.pending), MAX_FRAME - 1)
        self.assertEqual(len(next(framer.feed(b"\n"))), MAX_FRAME)

    def test_rejected_input_does_not_refresh_and_stale_snapshot_is_empty(self):
        self.connection.connect()
        self.assertEqual(self.kinds(GOLDEN[0]), ["first"])
        self.now += STALE_NS - 1
        self.assertEqual(self.kinds(GOLDEN[0]), ["duplicate"])
        self.assertEqual(self.kinds(mutate(seq=b"41")), ["out_of_order"])
        self.assertEqual(self.kinds(GOLDEN[0].replace(b"210072", b"210073")), ["crc_mismatch"])
        self.assertIsNotNone(self.connection.current())
        self.now += 1
        self.assertIsNone(self.connection.current())
        self.assertEqual(self.connection.poll().state, State.STALE)
        self.assertIsNone(self.connection.poll())
        self.assertIsNone(self.connection.current())
        self.assertEqual(self.kinds(mutate(seq=b"43", uptime=b"215072")), ["in_order"])
        self.assertEqual(self.connection.state, State.ONLINE)

    def test_waiting_times_out_and_discards_timed_out_partial(self):
        self.connection.connect()
        self.assertEqual(self.kinds(GOLDEN[0][:25]), [])
        self.now += STALE_NS
        self.assertEqual(self.connection.poll().kind, "stale")
        self.assertEqual(self.kinds(GOLDEN[0][25:]), ["expired_partial"])
        self.assertIsNone(self.connection.current())
        self.assertEqual(self.kinds(GOLDEN[0]), ["first"])

    def test_disconnect_invalidates_and_keeps_ordering(self):
        self.assertEqual(self.kinds(GOLDEN[0]), [])
        self.assertEqual(self.connection.connect().kind, "connected")
        self.assertEqual(self.kinds(GOLDEN[0]), ["first"])
        self.assertEqual(self.kinds(GOLDEN[0][:25]), [])
        self.assertEqual(self.connection.disconnect().state, State.OFFLINE)
        self.assertEqual(self.connection.connect().kind, "reconnected")
        self.assertIsNone(self.connection.current())
        self.assertEqual(self.kinds(GOLDEN[0]), ["duplicate"])
        self.assertIsNone(self.connection.current())
        self.assertEqual(self.kinds(mutate(seq=b"43", uptime=b"215072")), ["in_order"])

    def test_restart_and_retired_session(self):
        self.connection.connect()
        self.assertEqual(self.kinds(GOLDEN[0]), ["first"])
        self.assertEqual(self.kinds(GOLDEN[1]), ["reboot"])
        self.assertEqual(self.kinds(GOLDEN[0]), ["retired_session"])
        self.assertEqual(self.kinds(GOLDEN[2]), ["in_order"])
        self.assertEqual(self.connection.current().sequence, 1)

    def test_wrap_gap_half_range_and_uptime_regression(self):
        self.connection.connect()
        self.assertEqual(self.kinds(mutate(seq=b"4294967295", uptime=b"100")), ["first"])
        self.assertEqual(self.kinds(mutate(seq=b"0", uptime=b"200")), ["in_order"])
        self.assertEqual(self.kinds(mutate(seq=b"2147483648", uptime=b"201")), ["out_of_order"])
        self.assertEqual(self.kinds(mutate(seq=b"1", uptime=b"199")), ["out_of_order"])
        event = next(self.connection.feed(mutate(seq=b"3", uptime=b"300")))
        self.assertEqual((event.kind, event.missed), ("gap", 2))

    def test_retired_history_is_bounded(self):
        self.connection.connect()
        for session in range(RETIRED_SESSIONS + 20):
            self.kinds(mutate(session=f"{session:032x}".encode()))
        self.assertEqual(len(self.connection._retired), RETIRED_SESSIONS)

    def test_host_clock_regression_stops_operation(self):
        self.connection.connect()
        self.now -= 1
        with self.assertRaisesRegex(ValueError, "^host clock regressed$"):
            self.connection.poll()

    def test_input_at_deadline_reports_stale_before_recovery(self):
        self.connection.connect()
        self.kinds(GOLDEN[0])
        self.now += STALE_NS
        events = list(self.connection.feed(mutate(seq=b"43", uptime=b"215072")))
        self.assertEqual([(event.kind, event.state) for event in events],
                         [("stale", State.STALE), ("in_order", State.ONLINE)])


if __name__ == "__main__":
    unittest.main()

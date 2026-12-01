import unittest
from pathlib import Path
from unittest.mock import call, patch

import pi_uart_heartbeat as uart


class FramingTests(unittest.TestCase):
    def test_valid_version_one_and_crlf(self):
        line = b"BRAVION_HB v=1 seq=11 uptime_ms=55071 heap_free=8787843"
        self.assertEqual(uart.parse_frame(line), uart.Heartbeat(11, 55071, 8787843))
        self.assertEqual(uart.parse_frame(line + b"\r"), uart.Heartbeat(11, 55071, 8787843))

    def test_malformed_and_unsupported_versions(self):
        for line in (
            b"ESP-ROM:esp32s3",
            b"BRAVION_HB v=2 seq=0 uptime_ms=10 heap_free=99",
            b"BRAVION_HB v=1 seq=-1 uptime_ms=10 heap_free=99",
            b"BRAVION_HB v=1 seq=0 uptime_ms=10 heap_free=99 trailing",
            b"\xffBRAVION_HB v=1 seq=0 uptime_ms=10 heap_free=99",
            b"BRAVION_HB v=1 seq=4294967296 uptime_ms=10 heap_free=99",
            b"BRAVION_HB v=1 seq=0 uptime_ms=9223372036854775808 heap_free=99",
            b"BRAVION_HB v=1 seq=0 uptime_ms=10 heap_free=4294967296",
        ):
            with self.subTest(line=line):
                self.assertIsNone(uart.parse_frame(line))

    def test_maximum_c_field_values_are_valid(self):
        line = b"BRAVION_HB v=1 seq=4294967295 uptime_ms=9223372036854775807 heap_free=4294967295"
        self.assertEqual(uart.parse_frame(line), uart.Heartbeat((1 << 32) - 1, (1 << 63) - 1, (1 << 32) - 1))

    def test_lines_split_and_join_across_reads(self):
        framer = uart.LineFramer()
        self.assertEqual(list(framer.feed(b"first\r")), [])
        self.assertEqual(list(framer.feed(b"\nsecond\npar")), [b"first\r", b"second"])
        self.assertEqual(list(framer.feed(b"tial\n")), [b"partial"])

    def test_overlong_input_is_bounded_and_drops_one_line(self):
        framer = uart.LineFramer()
        self.assertEqual(list(framer.feed(b"a" * uart.MAX_LINE)), [])
        self.assertEqual(len(framer.buffer), uart.MAX_LINE)
        self.assertEqual(list(framer.feed(b"a" * 3000)), [])
        self.assertEqual(len(framer.buffer), 0)
        self.assertEqual(list(framer.feed(b"\nok\n")), [None, b"ok"])


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.tracker = uart.Tracker()
        self.tracker.connect(100)

    def receive(self, sequence, uptime, now=1000):
        return self.tracker.receive(uart.Heartbeat(sequence, uptime, 10), now)

    def test_missing_first_frame_then_recovery(self):
        self.assertIsNone(self.tracker.poll(100 + uart.STALE_NS - 1))
        self.assertEqual(self.tracker.poll(100 + uart.STALE_NS), "missing_heartbeat")
        self.assertEqual(self.tracker.state, "stale")
        self.assertIsNone(self.tracker.poll(100 + uart.STALE_NS + 1))
        self.assertEqual(self.receive(8, 40_000, 100 + uart.STALE_NS + 2), ("first", 0))
        self.assertEqual(self.tracker.state, "healthy")

    def test_sequence_gaps_and_progression(self):
        self.assertEqual(self.receive(3, 15_000), ("first", 0))
        self.assertEqual(self.receive(4, 20_000), ("in_order", 0))
        self.assertEqual(self.receive(7, 35_000), ("sequence_gap", 2))
        self.assertEqual(self.tracker.last_frame.sequence, 7)

    def test_duplicate_and_out_of_order_do_not_extend_freshness(self):
        self.assertEqual(self.receive(3, 15_000, 1000), ("first", 0))
        self.assertEqual(self.receive(3, 15_000, 2000), ("duplicate", 0))
        self.assertEqual(self.receive(2, 15_001, 3000), ("out_of_order", 0))
        self.assertEqual(self.tracker.poll(1000 + uart.STALE_NS), "stale_heartbeat")
        self.assertEqual(self.receive(4, 20_000, 2000 + uart.STALE_NS), ("in_order", 0))
        self.assertEqual(self.tracker.state, "healthy")

    def test_uint32_sequence_wrap_is_not_reboot(self):
        self.receive((1 << 32) - 1, 100_000)
        self.assertEqual(self.receive(0, 105_000), ("in_order", 0))

    def test_reconnect_keeps_sequence_context_without_stale_timer_leak(self):
        self.receive(9, 45_000)
        self.tracker.disconnect()
        self.assertEqual(self.tracker.state, "disconnected")
        self.assertIsNone(self.tracker.poll(100 + 2 * uart.STALE_NS))
        self.tracker.connect(500 + 2 * uart.STALE_NS)
        self.assertEqual(self.tracker.state, "waiting")
        self.assertIsNone(self.tracker.poll(700 + 2 * uart.STALE_NS))
        self.assertEqual(self.receive(11, 55_000, 1000 + 2 * uart.STALE_NS), ("sequence_gap", 1))

    def test_reboot_is_reported_when_seq_zero_rewinds_uptime(self):
        self.receive(9, 45_000)
        self.tracker.disconnect()
        self.tracker.connect(2000)
        self.assertEqual(self.receive(0, 50, 2001), ("unexpected_reboot", 0))
        self.assertEqual(self.receive(1, 5050, 3000), ("in_order", 0))

    def test_reboot_detects_missed_startup_frame(self):
        self.receive(9, 45_000, 1000)
        self.assertEqual(self.receive(2, 10_050, 2000), ("uptime_regression_pending", 0))
        self.assertEqual(self.tracker.last_seen_ns, 1000)
        self.assertEqual(self.receive(3, 15_050, 3000), ("unexpected_reboot", 0))

    def test_single_delayed_frame_does_not_mask_normal_stream(self):
        self.receive(9, 45_000)
        self.assertEqual(self.receive(7, 35_000), ("uptime_regression_pending", 0))
        self.assertEqual(self.receive(10, 50_000), ("in_order", 0))


class ConnectionLoopTests(unittest.TestCase):
    @patch.object(uart, "sleep")
    @patch.object(uart.os, "close")
    @patch.object(uart, "emit")
    @patch.object(uart, "read_connection", side_effect=[None, KeyboardInterrupt])
    @patch.object(uart, "open_uart", side_effect=[FileNotFoundError(2, "absent"), 4, 5])
    def test_retry_disconnect_reconnect_and_close(
        self, open_mock, read_mock, emit_mock, close_mock, sleep_mock
    ):
        with self.assertRaises(KeyboardInterrupt):
            uart.run(Path("/dev/serial/by-id/bench"))
        self.assertEqual(open_mock.call_count, 3)
        self.assertEqual(read_mock.call_count, 2)
        self.assertEqual(close_mock.call_args_list, [call(4), call(5)])
        self.assertEqual(sleep_mock.call_count, 2)
        self.assertEqual(
            [entry.args[0] for entry in emit_mock.call_args_list],
            ["waiting_for_uart", "connected", "disconnected", "connected"],
        )


if __name__ == "__main__":
    unittest.main()

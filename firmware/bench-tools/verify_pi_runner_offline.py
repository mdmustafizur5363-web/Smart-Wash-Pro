"""Replay synthetic decoded-session inputs in memory. No transport is opened.

Run from any directory: python3 -B firmware/bench-tools/verify_pi_runner_offline.py
"""

import io
import json
import sys
import tempfile
from pathlib import Path
from zlib import crc32

tools = Path(__file__).resolve().parent
sys.path.insert(0, str(tools))
import pi_v2_serial_bench as bench
from pi_uart_telemetry import Connection

base = (tools / "telemetry_golden.txt").read_bytes().splitlines()[0].split(b"*")[0].split(b"|")


def frame(sequence, session):
    fields = base.copy()
    fields[3:6] = [session, str(sequence).encode(), str(72 + sequence * 5000).encode()]
    payload = b"|".join(fields)
    return payload + b"*%08x\n" % crc32(payload)


def check(phase_file):
    clock = [1_000_000_000]
    bench.monotonic_ns = lambda: clock[0]
    logs = io.StringIO()
    observer = bench.Observer(logs, phase_file)
    observer.connection = Connection(clock=lambda: clock[0])
    observer.observe(observer.connection.connect())

    def burst(session, total):
        for index in range(total):
            observer.input(frame(index, session))
            clock[0] += 5_000_000_000

    burst(b"1" * 32, 100)
    phase_file.write_text("reset\n", encoding="ascii")
    observer.update_phase()
    clock[0] += 10_000_000_000
    observer.observe(observer.connection.poll())
    clock[0] += 1_000_000_000
    observer.input(b"rst:0x1 (POWERON),boot:0xb (SPI_FAST_FLASH_BOOT)\n")
    clock[0] += 1_000_000_000
    burst(b"2" * 32, 12)
    phase_file.write_text("usb_cycle\n", encoding="ascii")
    observer.update_phase()
    observer.observe(observer.connection.disconnect())
    observer.usb_added_ns = clock[0] + 1_000_000_000
    clock[0] += 2_000_000_000
    observer.observe(observer.connection.connect())
    burst(b"3" * 32, 12)
    records = [json.loads(line) for line in logs.getvalue().splitlines()]
    assert [row["count"] for row in records if row["event"] == "passive_frame_checkpoint"] == [12, 100]
    assert sum(row["event"] == "recovery_frame_checkpoint" for row in records) == 2
    assert [row["recovery_ns"] for row in records if row["event"] == "online_recovery"] == [10**9, 10**9]
    assert next(row for row in records if row["event"] == "stale")["current_invalidated"]
    assert not any("1" * 32 in line for line in logs.getvalue().splitlines())
    bad = frame(12, b"3" * 32).replace(b"320000", b"320001")
    try:
        observer.input(bad)
    except bench.Stop as error:
        assert "crc_mismatch" in str(error)
    else:
        raise AssertionError("bad CRC was not rejected")


with tempfile.TemporaryDirectory() as temporary:
    phase = Path(temporary) / "phase"
    phase.write_text("passive\n", encoding="ascii")
    check(phase)
print("Synthetic adapter acceptance paths passed without opening UART.")

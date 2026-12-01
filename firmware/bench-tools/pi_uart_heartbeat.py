"""Read the BRAVION UART heartbeat on an isolated Linux bench."""

import argparse
import json
import os
import re
import select
import stat
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from time import monotonic_ns, sleep

MAX_LINE = 128
READ_SIZE = 512
STALE_NS = 15_000_000_000
SEQUENCE_MASK = (1 << 32) - 1
FRAME_PATTERN = re.compile(
    rb"BRAVION_HB v=1 seq=([0-9]{1,10}) uptime_ms=([0-9]{1,19}) heap_free=([0-9]{1,10})"
)


@dataclass(frozen=True, slots=True)
class Heartbeat:
    sequence: int
    uptime_ms: int
    heap_free: int


def parse_frame(line: bytes) -> Heartbeat | None:
    match = FRAME_PATTERN.fullmatch(line.removesuffix(b"\r")) if len(line) <= MAX_LINE else None
    if match is None:
        return None
    sequence, uptime, heap = map(int, match.groups())
    if sequence > SEQUENCE_MASK or uptime >= 1 << 63 or heap > SEQUENCE_MASK:
        return None
    return Heartbeat(sequence, uptime, heap)


class LineFramer:
    """Keep at most one bounded line. Drop an oversized line through its newline."""

    def __init__(self) -> None:
        self.buffer = bytearray()
        self.discarding = False

    def feed(self, chunk: bytes) -> Iterator[bytes | None]:
        for byte in chunk:
            if byte == 10:
                yield None if self.discarding else bytes(self.buffer)
                self.buffer.clear()
                self.discarding = False
            elif not self.discarding:
                if len(self.buffer) == MAX_LINE:
                    self.buffer.clear()
                    self.discarding = True
                else:
                    self.buffer.append(byte)


class Tracker:
    """Observe freshness and sequence continuity without retaining a frame history."""

    def __init__(self) -> None:
        self.state = "disconnected"
        self.last_frame: Heartbeat | None = None
        self.reboot_candidate: Heartbeat | None = None
        self.connected_at_ns = 0
        self.last_seen_ns: int | None = None

    def connect(self, now: int) -> None:
        self.state = "waiting"
        self.connected_at_ns = now
        self.last_seen_ns = None
        self.reboot_candidate = None

    def disconnect(self) -> None:
        self.state = "disconnected"
        self.last_seen_ns = None
        self.reboot_candidate = None

    def poll(self, now: int) -> str | None:
        if self.state not in ("waiting", "healthy"):
            return None
        last = self.last_seen_ns if self.last_seen_ns is not None else self.connected_at_ns
        if now - last < STALE_NS:
            return None
        self.state = "stale"
        return "missing_heartbeat" if self.last_seen_ns is None else "stale_heartbeat"

    def receive(self, frame: Heartbeat, now: int) -> tuple[str, int]:
        if self.state == "disconnected":
            return "disconnected", 0
        previous = self.last_frame
        outcome = "first"
        missed = 0
        if previous is not None:
            delta = (frame.sequence - previous.sequence) & SEQUENCE_MASK
            if frame.uptime_ms < previous.uptime_ms:
                candidate = self.reboot_candidate
                follows_candidate = (
                    candidate is not None
                    and frame.sequence == candidate.sequence + 1
                    and frame.uptime_ms > candidate.uptime_ms
                )
                if frame.sequence != 0 and not follows_candidate:
                    self.reboot_candidate = frame
                    return "uptime_regression_pending", 0
                outcome = "unexpected_reboot"
            elif delta == 0:
                self.reboot_candidate = None
                return "duplicate", 0
            elif delta >= 1 << 31 or frame.uptime_ms == previous.uptime_ms:
                self.reboot_candidate = None
                return "out_of_order", 0
            else:
                missed = delta - 1
                outcome = "sequence_gap" if missed else "in_order"
        self.reboot_candidate = None
        self.last_frame = frame
        self.last_seen_ns = now
        self.state = "healthy"
        return outcome, missed


def open_uart(link: Path) -> int:
    import fcntl
    import termios

    target = link.resolve(strict=True)
    if target.parent != Path("/dev") or not re.fullmatch(r"ttyUSB[0-9]+", target.name):
        raise ValueError("The stable link must resolve to a USB serial tty under /dev")
    node = target.stat()
    if not stat.S_ISCHR(node.st_mode):
        raise ValueError("The selected path is not a serial character device")
    usb = (Path("/sys/class/tty") / target.name / "device").resolve(strict=True)
    for parent in (usb, *usb.parents):
        vendor = parent / "idVendor"
        product = parent / "idProduct"
        if vendor.is_file() and product.is_file():
            if (vendor.read_text().strip(), product.read_text().strip()) == ("10c4", "ea60"):
                break
            raise ValueError("The selected UART is not the expected CP210x bridge")
    else:
        raise ValueError("The selected tty has no verifiable USB identity")

    fd = os.open(target, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        fcntl.ioctl(fd, termios.TIOCEXCL)
        if link.resolve(strict=True) != target or os.fstat(fd).st_rdev != node.st_rdev:
            raise OSError("The UART changed while opening it")
        attrs = termios.tcgetattr(fd)
        attrs[:6] = [0, 0, termios.CS8 | termios.CREAD | termios.CLOCAL, 0, termios.B115200, termios.B115200]
        attrs[6][termios.VMIN] = 1
        attrs[6][termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except BaseException:
        os.close(fd)
        raise
    return fd


def emit(event: str, now: int, **data: object) -> None:
    print(json.dumps({"event": event, "host_monotonic_ns": now, **data}), flush=True)


def read_connection(fd: int, tracker: Tracker) -> None:
    framer = LineFramer()
    last_invalid = -1_000_000_000
    while True:
        readable, _, _ = select.select([fd], [], [], 0.25)
        now = monotonic_ns()
        if timeout := tracker.poll(now):
            emit(timeout, now)
        if not readable:
            continue
        try:
            chunk = os.read(fd, READ_SIZE)
        except BlockingIOError:
            continue
        if not chunk:
            return
        for line in framer.feed(chunk):
            frame = parse_frame(line) if line is not None else None
            if frame is None:
                if now - last_invalid >= 1_000_000_000:
                    emit("ignored_uart_input", now, oversized=line is None)
                    last_invalid = now
                continue
            outcome, missed = tracker.receive(frame, now)
            emit(outcome, now, **asdict(frame), missed=missed)


def run(link: Path) -> None:
    tracker = Tracker()
    waiting_reported = False
    while True:
        try:
            fd = open_uart(link)
        except OSError as error:
            if not waiting_reported:
                emit("waiting_for_uart", monotonic_ns(), errno=error.errno)
                waiting_reported = True
            sleep(1)
            continue
        waiting_reported = False
        now = monotonic_ns()
        tracker.connect(now)
        try:
            emit("connected", now, baud=115200)
            read_connection(fd, tracker)
        except OSError:
            pass
        finally:
            os.close(fd)
            tracker.disconnect()
        emit("disconnected", monotonic_ns())
        sleep(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", type=Path, help="The previously verified /dev/serial/by-id link")
    args = parser.parse_args()
    if args.port.parent != Path("/dev/serial/by-id"):
        parser.error("provide a stable /dev/serial/by-id link")
    if os.name != "posix":
        parser.error("this reader uses Linux USB serial devices")
    try:
        run(args.port)
    except KeyboardInterrupt:
        emit("stopped", monotonic_ns())
    except ValueError as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()

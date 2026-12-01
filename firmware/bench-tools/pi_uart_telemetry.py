"""Offline decoder and connection state for the BRAVION v2 bench stream."""

import json
import re
import sys
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from enum import StrEnum
from time import monotonic_ns
from zlib import crc32

MAX_FRAME = 192
MAX_READ = 512
PROTOCOL_VERSION = 2
STALE_NS = 15_000_000_000
SEQUENCE_MASK = (1 << 32) - 1
RETIRED_SESSIONS = 8


class MemoryState(StrEnum):
    AVAILABLE = "A"
    DISABLED = "D"
    UNAVAILABLE = "U"


class SensorState(StrEnum):
    NOT_CONNECTED = "N"
    UNSUPPORTED = "U"
    FAULT = "F"


class State(StrEnum):
    OFFLINE = "offline"
    WAITING = "waiting"
    ONLINE = "online"
    STALE = "stale"


class DecodeError(ValueError):
    """A fixed error code without any incoming data in its text."""


@dataclass(frozen=True, slots=True)
class Heap:
    free_bytes: int
    min_free_bytes: int
    largest_free_bytes: int


@dataclass(frozen=True, slots=True)
class Sensors:
    load: SensorState
    turbidity: SensorState
    water_temperature: SensorState
    water_level: SensorState


@dataclass(frozen=True, slots=True)
class Telemetry:
    firmware_version: str
    session: str
    sequence: int
    uptime_ms: int
    internal: Heap
    external_state: MemoryState
    external: Heap | None
    sensors: Sensors
    protocol_version: int = PROTOCOL_VERSION
    message_type: str = "HB"


DECIMAL = re.compile(rb"(?:0|[1-9][0-9]{0,18})")
FIRMWARE = re.compile(rb"(?:0|[1-9][0-9]{0,2})(?:\.(?:0|[1-9][0-9]{0,2})){2}-bench")
SESSION = re.compile(rb"[0-9a-f]{32}")
CHECKSUM = re.compile(rb"[0-9a-f]{8}")


def number(field: bytes, maximum: int) -> int:
    if not DECIMAL.fullmatch(field) or (value := int(field)) > maximum:
        raise DecodeError("numeric_field")
    return value


def heap(fields: list[bytes]) -> Heap:
    free, minimum, largest = (number(field, SEQUENCE_MASK) for field in fields)
    if minimum > free or largest > free:
        raise DecodeError("heap_inconsistent")
    return Heap(free, minimum, largest)


def decode_frame(wire: bytes) -> Telemetry:
    if len(wire) > MAX_FRAME:
        raise DecodeError("oversized")
    if not wire.endswith(b"\n"):
        raise DecodeError("missing_terminator")
    line = wire[:-1].removesuffix(b"\r")
    if line.startswith(b"BRAVION_HB "):
        raise DecodeError("legacy_v1")
    if not line.startswith(b"BRAVION_TLM|"):
        raise DecodeError("unrecognized_prefix")
    payload, separator, checksum = line.rpartition(b"*")
    if not separator or not CHECKSUM.fullmatch(checksum):
        raise DecodeError("checksum_format")
    if crc32(payload) != int(checksum, 16):
        raise DecodeError("crc_mismatch")

    fields = payload.split(b"|")
    if fields[1] != b"2":
        raise DecodeError("unsupported_version")
    if len(fields) != 18:
        raise DecodeError("field_count")
    if not FIRMWARE.fullmatch(fields[2]) or not SESSION.fullmatch(fields[3]) or fields[6] != b"HB":
        raise DecodeError("header_field")
    try:
        external_state = MemoryState(fields[10].decode("ascii"))
        sensors = Sensors(*(SensorState(field.decode("ascii")) for field in fields[14:18]))
    except ValueError:
        raise DecodeError("availability_field") from None

    external = None
    if external_state is MemoryState.AVAILABLE:
        external = heap(fields[11:14])
    elif fields[11:14] != [b"-", b"-", b"-"]:
        raise DecodeError("external_values_unavailable")

    return Telemetry(
        firmware_version=fields[2].decode("ascii"),
        session=fields[3].decode("ascii"),
        sequence=number(fields[4], SEQUENCE_MASK),
        uptime_ms=number(fields[5], (1 << 63) - 1),
        internal=heap(fields[7:10]),
        external_state=external_state,
        external=external,
        sensors=sensors,
    )


class LineFramer:
    """Retain at most one partial line and discard oversize data through LF."""

    def __init__(self) -> None:
        self.pending = bytearray()
        self.discard_reason: str | None = None

    def expire(self) -> None:
        if self.pending:
            self.pending.clear()
            self.discard_reason = "expired_partial"

    def feed(self, chunk: bytes) -> Iterator[bytes | str]:
        for byte in chunk:
            if byte == 10:
                frame = self.discard_reason or bytes(self.pending) + b"\n"
                self.pending.clear()
                self.discard_reason = None
                yield frame
            elif self.discard_reason is None:
                if len(self.pending) == MAX_FRAME - 1:
                    self.pending.clear()
                    self.discard_reason = "oversized"
                else:
                    self.pending.append(byte)


@dataclass(frozen=True, slots=True)
class Event:
    kind: str
    state: State
    host_monotonic_ns: int
    frame: Telemetry | None = None
    missed: int = 0


class Connection:
    """Track one transport. Consume each feed iterator before handling more events."""

    def __init__(self, clock: Callable[[], int] = monotonic_ns) -> None:
        self.state = State.OFFLINE
        self._clock = clock
        self._last_clock = -1
        self._last_valid = 0
        self._current: Telemetry | None = None
        self._order: tuple[str, int, int] | None = None
        self._retired: deque[str] = deque(maxlen=RETIRED_SESSIONS)
        self._framer = LineFramer()
        self._previous_connection = False

    def _now(self) -> int:
        now = self._clock()
        if now < self._last_clock:
            raise ValueError("host clock regressed")
        self._last_clock = now
        return now

    def connect(self) -> Event:
        if self.state is not State.OFFLINE:
            raise RuntimeError("disconnect before opening a new transport")
        now = self._now()
        self.state = State.WAITING
        self._last_valid = now
        kind = "reconnected" if self._previous_connection else "connected"
        self._previous_connection = True
        return Event(kind, self.state, now)

    def disconnect(self) -> Event:
        now = self._now()
        self.state = State.OFFLINE
        self._current = None
        self._framer = LineFramer()
        return Event("disconnected", self.state, now)

    def _expire(self, now: int) -> Event | None:
        if self.state in (State.WAITING, State.ONLINE) and now - self._last_valid >= STALE_NS:
            self.state = State.STALE
            self._current = None
            self._framer.expire()
            return Event("stale", self.state, now)
        return None

    def poll(self) -> Event | None:
        return self._expire(self._now())

    def current(self) -> Telemetry | None:
        now = self._now()
        return self._current if now - self._last_valid < STALE_NS else None

    def feed(self, chunk: bytes) -> Iterator[Event]:
        if self.state is State.OFFLINE:
            return
        now = self._now()
        if stale := self._expire(now):
            yield stale
        for wire in self._framer.feed(chunk):
            if isinstance(wire, str):
                yield Event(wire, self.state, now)
                continue
            try:
                frame = decode_frame(wire)
            except DecodeError as error:
                yield Event(str(error), self.state, now)
                continue
            yield self._accept(frame, now)

    def _accept(self, frame: Telemetry, now: int) -> Event:
        kind, missed = "first", 0
        if frame.session in self._retired:
            return Event("retired_session", self.state, now)
        if self._order is not None:
            session, sequence, uptime = self._order
            if frame.session != session:
                self._retired.append(session)
                kind = "reboot"
            else:
                delta = (frame.sequence - sequence) & SEQUENCE_MASK
                if delta == 0:
                    return Event("duplicate", self.state, now)
                if delta >= 1 << 31 or frame.uptime_ms <= uptime:
                    return Event("out_of_order", self.state, now)
                missed = delta - 1
                kind = "gap" if missed else "in_order"
        self._order = (frame.session, frame.sequence, frame.uptime_ms)
        self._current = frame
        self._last_valid = now
        self.state = State.ONLINE
        return Event(kind, self.state, now, frame, missed)


def main() -> None:
    """Replay bytes from stdin. The caller owns the transport and the clock."""
    connection = Connection()
    print(json.dumps(asdict(connection.connect())))
    while chunk := sys.stdin.buffer.read(MAX_READ):
        for event in connection.feed(chunk):
            print(json.dumps(asdict(event)))
    print(json.dumps(asdict(connection.disconnect())))


if __name__ == "__main__":
    main()

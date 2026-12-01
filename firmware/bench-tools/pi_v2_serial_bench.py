"""Read-only transport for the isolated v2 bench, after separate UART approval."""

import argparse
import errno
import fcntl
import hashlib
import json
import os
import re
import subprocess
import termios
from array import array
from dataclasses import asdict
from pathlib import Path
from select import select
from time import monotonic_ns, sleep

from pi_uart_heartbeat import open_uart
from pi_uart_telemetry import MAX_READ, Connection, Event, LineFramer, State

TAG = "cf16249f2aac7352"
PHASES = ("passive", "reset", "usb_cycle")
TIOCGEXCL = getattr(termios, "TIOCGEXCL", 0x80045440)
FAULT = re.compile(
    rb"guru meditation|panic(?:'ed)?|brown[- ]?out|WDT_SYS_RST|watchdog (?:reset|got triggered)|"
    rb"invalid header|no bootable app|SPI SRAM memory test fail",
    re.I,
)
ROM = re.compile(rb"^rst:0x[0-9a-f]+ \(([A-Z0-9_]+)\),boot:0x[0-9a-f]+ \(([A-Z0-9_]+)\)", re.I)


class Stop(Exception):
    pass


def select_link() -> Path:
    matches = [
        path for path in Path("/dev/serial/by-id").glob("*")
        if path.is_symlink() and hashlib.sha256(path.name.encode()).hexdigest()[:16] == TAG
    ]
    if len(matches) != 1:
        raise Stop("expected one accepted stable by-id tag")
    return matches[0]


def usb_identity(node: Path) -> str | None:
    try:
        return f"{(node / 'idVendor').read_text().strip()}:{(node / 'idProduct').read_text().strip()}"
    except FileNotFoundError:
        return None


def usb_parent(target: Path) -> Path:
    tty = (Path("/sys/class/tty") / target.name / "device").resolve(strict=True)
    if (tty / "driver").resolve(strict=True).name != "cp210x":
        raise Stop("expected cp210x driver")
    for parent in (tty, *tty.parents):
        if usb_identity(parent) == "10c4:ea60":
            return parent
    raise Stop("verified tty lacks the expected USB identity")


def exclusive_open(link: Path, expected_usb: Path) -> int:
    target = link.resolve(strict=True)
    if usb_parent(target) != expected_usb:
        raise Stop("USB bus port changed")
    probe = subprocess.run(["fuser", str(target)], env={**os.environ, "LC_ALL": "C"},
                           capture_output=True, check=False, timeout=5)
    if probe.returncode != 1 or probe.stdout or probe.stderr:
        raise Stop("visible tty holder or invalid fuser result")
    fd = open_uart(link)
    try:
        actual = array("i", [0])
        fcntl.ioctl(fd, TIOCGEXCL, actual, True)
        inputs, _, cflag, _, speed_in, speed_out, _ = termios.tcgetattr(fd)
        if (not actual[0] or fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY
                or speed_in != termios.B115200 or speed_out != termios.B115200
                or cflag & termios.CSIZE != termios.CS8
                or cflag & (termios.PARENB | termios.CSTOPB | termios.CRTSCTS)
                or inputs & (termios.IXON | termios.IXOFF | termios.IXANY)):
            raise Stop("exclusive read-only 115200 8N1 configuration did not verify")
    except BaseException:
        os.close(fd)
        raise
    return fd


class Observer:
    def __init__(self, evidence, phase_file: Path) -> None:
        self.evidence = evidence
        self.phase_file = phase_file
        self.phase = "passive"
        self.connection = Connection()
        self.lines = LineFramer()
        self.last_frame_ns = None
        self.last_uptime_ms = None
        self.rom_ns = None
        self.usb_added_ns = None
        self.usb_present = True
        self.consecutive = 0
        self.stale_seen = False
        self.reboot_seen = False

    def record(self, event: str, now: int | None = None, **fields) -> None:
        item = {"event": event, "host_monotonic_ns": monotonic_ns() if now is None else now,
                "phase": self.phase, **fields}
        print(json.dumps(item, separators=(",", ":")), file=self.evidence, flush=True)

    def update_phase(self) -> None:
        with self.phase_file.open("rb") as control:
            requested = control.read(32).strip().decode("ascii")
        if requested != self.phase:
            expected = PHASES[PHASES.index(self.phase) + 1:][:1]
            if (requested,) != expected:
                raise Stop("invalid action-window progression")
            if self.phase == "passive" and self.consecutive < 100:
                raise Stop("passive 100-frame gate is incomplete")
            if self.phase == "reset" and (not self.reboot_seen or self.consecutive < 12):
                raise Stop("RESET recovery gate is incomplete")
            self.phase = requested
            self.rom_ns = None
            self.reboot_seen = False
            self.record("owner_action_window")

    def observe(self, event: Event, wire: bytes | None = None) -> None:
        fields = {"state": event.state}
        if event.kind == "stale":
            snapshot_empty = self.connection.current() is None
            fields.update(current_invalidated=snapshot_empty, last_frame_ns=self.last_frame_ns,
                          usb_present=self.usb_present)
            if self.last_frame_ns is not None:
                fields["last_frame_to_stale_ns"] = event.host_monotonic_ns - self.last_frame_ns
            self.record(event.kind, event.host_monotonic_ns, **fields)
            if self.phase != "reset" or self.stale_seen or not snapshot_empty or not self.usb_present:
                raise Stop("unplanned stale event or stale data remained eligible")
            self.stale_seen = True
            return
        if event.frame is not None:
            frame = event.frame
            item = asdict(frame)
            item["session"] = hashlib.sha256(frame.session.encode("ascii")).hexdigest()[:16]
            self.record(event.kind, event.host_monotonic_ns, **fields, frame=item, wire_bytes=len(wire),
                        crc32=wire.rstrip(b"\r\n").rsplit(b"*", 1)[1].decode("ascii"),
                        crc_ok=True, missed=event.missed)
            if event.kind == "gap" or (event.kind == "reboot" and self.phase == "passive"):
                raise Stop("sequence gap or unexpected boot session")
            if frame.firmware_version != "0.2.0-bench" or frame.external is None or frame.external_state != "A":
                raise Stop("unexpected firmware or external heap availability")
            if (not 0 < frame.internal.free_bytes <= 524288 or not 0 < frame.external.free_bytes <= 8388608
                    or set(asdict(frame.sensors).values()) != {"N"}):
                raise Stop("unexpected heap bounds or sensor availability")
            if event.kind == "in_order" and self.last_frame_ns is not None:
                elapsed = event.host_monotonic_ns - self.last_frame_ns
                esp_elapsed = frame.uptime_ms - self.last_uptime_ms
                if not 4_000_000_000 <= elapsed <= 6_000_000_000 or not 4500 <= esp_elapsed <= 5500:
                    raise Stop("heartbeat interval outside acceptance bounds")
                if not self.reboot_seen and ((self.phase == "reset" and self.stale_seen) or
                                            (self.phase == "usb_cycle" and self.usb_added_ns is not None)):
                    raise Stop("transport recovered without a new boot session")
            self.last_frame_ns = event.host_monotonic_ns
            self.last_uptime_ms = frame.uptime_ms
            if event.kind == "reboot":
                reference = self.rom_ns if self.phase == "reset" else self.usb_added_ns
                if (self.reboot_seen or reference is None or
                        (self.phase == "reset" and (not self.stale_seen or frame.sequence != 0))):
                    raise Stop("unexpected or incomplete reboot transition")
                self.reboot_seen = True
                self.consecutive = 0
                self.record("online_recovery", event.host_monotonic_ns, reference_ns=reference,
                            recovery_ns=event.host_monotonic_ns - reference)
            self.consecutive += 1
            if self.phase == "passive" and self.consecutive in (12, 100):
                self.record("passive_frame_checkpoint", event.host_monotonic_ns, count=self.consecutive)
            if self.phase != "passive" and self.reboot_seen and self.consecutive == 12:
                self.record("recovery_frame_checkpoint", event.host_monotonic_ns, count=12)
            return
        self.record(event.kind, event.host_monotonic_ns, **fields)
        if event.kind not in ("connected", "reconnected", "disconnected"):
            raise Stop(f"rejected telemetry: {event.kind}")

    def input(self, data: bytes) -> None:
        for wire in self.lines.feed(data):
            if isinstance(wire, str):
                self.record("rejected_line", reason=wire)
                raise Stop("oversized UART line")
            if FAULT.search(wire):
                raise Stop("unexpected UART fault signature")
            if reset := ROM.search(wire):
                self.rom_ns = monotonic_ns()
                mode = reset[2].decode("ascii")
                self.record("rom_boot", self.rom_ns, reason=reset[1].decode("ascii"), mode=mode)
                if mode != "SPI_FAST_FLASH_BOOT" or (self.phase == "passive" and self.last_frame_ns is not None):
                    raise Stop("unexpected ROM boot")
            if wire.startswith((b"BRAVION_TLM", b"BRAVION_HB")):
                for event in self.connection.feed(wire):
                    self.observe(event, wire)

    def run(self) -> None:
        link = select_link()
        usb = usb_parent(link.resolve(strict=True))
        fd = None
        disconnected_once = False
        try:
            while True:
                self.update_phase()
                identity = usb_identity(usb)
                if identity not in (None, "10c4:ea60"):
                    raise Stop("different USB identity at the expected bus port")
                present = identity is not None
                if present != self.usb_present:
                    now = monotonic_ns()
                    self.record("usb_added" if present else "usb_removed", now, tag=TAG)
                    if self.phase != "usb_cycle":
                        raise Stop("unplanned USB presence change")
                    if present:
                        self.usb_added_ns = now
                    self.usb_present = present
                if fd is None:
                    if present and link.exists() and (not disconnected_once or self.usb_added_ns is not None):
                        try:
                            fd = exclusive_open(link, usb)
                        except FileNotFoundError:
                            if self.phase != "usb_cycle":
                                raise
                            sleep(0.2)
                            continue
                        self.record("port_opened", tag=TAG, tty=link.resolve().name, baud=115200,
                                    format="8N1", exclusive=True, read_only=True)
                        self.observe(self.connection.connect())
                    else:
                        sleep(0.2)
                    continue
                readable, _, _ = select([fd], [], [], 0.2)
                if event := self.connection.poll():
                    self.observe(event)
                if not readable:
                    continue
                try:
                    data = os.read(fd, MAX_READ)
                except BlockingIOError:
                    continue
                except OSError as error:
                    if error.errno not in (errno.EIO, errno.ENODEV, errno.ENXIO):
                        raise
                    data = b""
                if data:
                    self.input(data)
                    continue
                os.close(fd)
                fd = None
                self.lines = LineFramer()
                self.observe(self.connection.disconnect())
                if self.phase != "usb_cycle" or disconnected_once or self.connection.state is not State.OFFLINE:
                    raise Stop("unplanned transport disconnect")
                disconnected_once = True
        finally:
            if fd is not None:
                os.close(fd)
            self.record("port_closed")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-directory", type=Path, required=True)
    directory = parser.parse_args().run_directory
    os.umask(0o077)
    with (directory / "v2-uart-sanitized.jsonl").open("x", encoding="utf-8") as evidence:
        observer = Observer(evidence, directory / "phase")
        try:
            observer.run()
        except KeyboardInterrupt:
            observer.record("operator_stopped")
            return 0
        except Stop as error:
            observer.record("acceptance_stop", reason=str(error))
        except (OSError, ValueError, subprocess.SubprocessError):
            observer.record("acceptance_stop", reason="unexpected host, serial or configuration error")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

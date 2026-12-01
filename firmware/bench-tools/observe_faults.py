"""Observe the existing read-only bench reader during owner-controlled USB and RESET tests."""

import fcntl
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import termios
import threading
from array import array
from pathlib import Path
from time import monotonic_ns

import pi_uart_heartbeat as reader

LINK_TAG = "cf16249f2aac7352"
PHASES = ("baseline", "reset_hold", "reset_release", "usb_disconnect", "usb_reconnect")
TIOCGEXCL = getattr(termios, "TIOCGEXCL", 0x80045440)  # Pi asm-generic _IOR('T', 0x40, int)
ORIGINAL_OPEN = reader.open_uart
ORIGINAL_PARSE = reader.parse_frame
FAULT = re.compile(
    rb"guru meditation|panic(?:'ed)?|abort\(\) was called|assert failed|brown[- ]?out|"
    rb"watchdog (?:reset|got triggered)|(?:TASK|INT|RTC|TG0|TG1)[_ ]?WDT|wdt timeout|"
    rb"psram enabled in this build but not detected|spiram.+(?:failed|error)|invalid header|no bootable app",
    re.I,
)
ROM = re.compile(rb"rst:0x[0-9a-f]+ \(([A-Z0-9_]+)\),boot:0x[0-9a-f]+ \(([A-Z0-9_]+)\)", re.I)
APP = re.compile(rb"bravion: BRAVION bench firmware ([0-9a-z.-]+) \(bravion_esp32s3_bench\)", re.I)


class AcceptanceStop(Exception):
    pass


class AcceptanceComplete(Exception):
    pass


def verified_link():
    matches = [
        path for path in Path("/dev/serial/by-id").glob("*")
        if path.is_symlink() and hashlib.sha256(path.name.encode()).hexdigest()[:16] == LINK_TAG
    ]
    if len(matches) != 1:
        raise AcceptanceStop("expected one verified stable by-id link")
    return matches[0]


def usb_device(target):
    uart = (Path("/sys/class/tty") / target.name / "device").resolve(strict=True)
    if (uart / "driver").resolve(strict=True).name != "cp210x":
        raise AcceptanceStop("unexpected serial driver")
    for parent in (uart, *uart.parents):
        if (parent / "idVendor").exists():
            if identity(parent) != "10c4:ea60":
                raise AcceptanceStop("unexpected USB VID/PID")
            return parent
    raise AcceptanceStop("no USB ancestor for the verified tty")


def identity(path):
    try:
        return f"{(path / 'idVendor').read_text().strip()}:{(path / 'idProduct').read_text().strip()}"
    except FileNotFoundError:
        return None


def verify_no_holder(target):
    result = subprocess.run(
        ["fuser", str(target)], env={**os.environ, "LC_ALL": "C"},
        capture_output=True, timeout=5, check=False,
    )
    if result.returncode != 1 or result.stdout or result.stderr:
        raise AcceptanceStop("visible port holder or failed fuser check")
    for unit in ("ModemManager.service", f"serial-getty@{target.name}.service"):
        status = subprocess.run(["systemctl", "is-active", "--quiet", unit], timeout=5, check=False)
        if status.returncode not in (3, 4):
            raise AcceptanceStop("active competing serial service or failed service check")


class Observation:
    def __init__(self, run, capture):
        self.run = run
        self.capture = capture
        self.link = verified_link()
        self.usb = usb_device(self.link.resolve(strict=True))
        self.lock = threading.RLock()
        self.quit = threading.Event()
        self.thread = threading.Thread(target=self.watch_usb, daemon=True)
        self.phase = PHASES[0]
        self.state = "offline"
        self.action_ns = None
        self.held_stale = False
        self.usb_present = True
        self.usb_removed = None
        self.usb_added = None
        self.disconnected = None
        self.connected = None
        self.offline_checkpoint = False
        self.boot = None
        self.app = None
        self.last_frame = None
        self.last_heartbeat = None
        self.count = 0
        self.open_count = 0
        self.completion_ready = False
        self.watcher_error = None

    def record(self, kind, **data):
        with self.lock:
            item = dict(event=kind, host_monotonic_ns=monotonic_ns(), phase=self.phase, state=self.state, **data)
            encoded = json.dumps(item, separators=(",", ":"))
            self.capture.write(encoded + "\n")
            print(encoded, flush=True)
            return item["host_monotonic_ns"]

    def advance_phase(self, phase):
        pending = self.run / "phase.next"
        pending.write_text(phase + "\n", encoding="ascii")
        pending.replace(self.run / "phase")
        self.synchronize()

    def synchronize(self):
        updated = (self.run / "phase").read_text(encoding="ascii").strip()
        if updated == self.phase:
            return
        if updated not in PHASES or PHASES.index(updated) != PHASES.index(self.phase) + 1:
            raise AcceptanceStop("invalid action-window order")
        ready = {
            "reset_hold": self.state == "online" and self.count >= 2,
            "reset_release": self.held_stale and self.state == "stale",
            "usb_disconnect": self.state == "online" and self.count >= 12,
            "usb_reconnect": self.offline_checkpoint,
        }
        if not ready[updated]:
            raise AcceptanceStop("action window requested before preceding checkpoint")
        self.phase = updated
        self.action_ns = self.record("owner_action_window")
        if updated in ("reset_release", "usb_reconnect"):
            self.count = 0
            self.boot = self.app = None

    def maybe_offline(self):
        if self.usb_removed is not None and self.disconnected is not None and not self.offline_checkpoint:
            self.offline_checkpoint = True
            self.record("usb_offline_checkpoint", usb_observed_absent_ns=self.usb_removed,
                        reader_disconnected_ns=self.disconnected,
                        reader_minus_usb_observation_ns=self.disconnected - self.usb_removed,
                        observation_poll_interval_ms=20)

    def watch_usb(self):
        try:
            while not self.quit.wait(0.02):
                with self.lock:
                    self.synchronize()
                    current = identity(self.usb)
                    if current not in (None, "10c4:ea60"):
                        raise AcceptanceStop("USB identity changed")
                    present = current is not None
                    if present == self.usb_present:
                        continue
                    self.usb_present = present
                    if not present:
                        self.usb_removed = self.record("usb_bridge_removed")
                        if self.phase != "usb_disconnect":
                            raise AcceptanceStop("unplanned USB removal")
                        self.maybe_offline()
                    else:
                        self.usb_added = self.record("usb_bridge_added", vid_pid=current)
                        if self.phase != "usb_reconnect":
                            raise AcceptanceStop("unplanned USB attachment")
        except (AcceptanceStop, OSError) as error:
            self.watcher_error = str(error) if isinstance(error, AcceptanceStop) else "USB observer failed"
            if not self.quit.is_set():
                os.kill(os.getpid(), signal.SIGUSR1)

    def open(self, link):
        with self.lock:
            self.synchronize()
            if not link.exists():
                if self.phase not in ("usb_disconnect", "usb_reconnect"):
                    raise AcceptanceStop("verified link absent outside USB action window")
                raise FileNotFoundError(2, "verified UART absent")
            if verified_link() != link:
                raise AcceptanceStop("stable link identity changed")
            target = link.resolve(strict=True)
            if usb_device(target) != self.usb:
                raise AcceptanceStop("USB bus path changed")
            if self.open_count and self.phase != "usb_reconnect":
                raise AcceptanceStop("unplanned serial reopen")
        verify_no_holder(target)
        try:
            fd = ORIGINAL_OPEN(link)
        except (OSError, ValueError):
            raise AcceptanceStop("verified UART could not be opened and configured") from None
        try:
            attrs = termios.tcgetattr(fd)
            exclusive = array("i", [0])
            fcntl.ioctl(fd, TIOCGEXCL, exclusive, True)
            cflag = attrs[2]
            read_only = (fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE) == os.O_RDONLY
            uart_ok = (
                attrs[4] == attrs[5] == termios.B115200 and cflag & termios.CSIZE == termios.CS8
                and not cflag & (termios.PARENB | termios.CSTOPB | termios.CRTSCTS)
                and not attrs[0] & (termios.IXON | termios.IXOFF | termios.IXANY)
            )
            if not exclusive[0] or not read_only or not uart_ok:
                raise AcceptanceStop("exclusive read-only 115200 8N1 UART settings not applied")
            with self.lock:
                self.open_count += 1
                self.record("uart_settings", baud=115200, data_bits=8, parity=False, stop_bits=1,
                            flow_control=False, read_only=True, kernel_exclusive=True,
                            vid_pid="10c4:ea60", driver="cp210x", by_id_tag=LINK_TAG, tty=target.name)
            return fd
        except BaseException:
            os.close(fd)
            raise

    def parse(self, line):
        with self.lock:
            self.synchronize()
            if FAULT.search(line):
                raise AcceptanceStop("unexpected UART fault signature")
            if match := ROM.search(line):
                reason, boot_mode = (part.decode("ascii") for part in match.groups())
                self.boot = self.record("rom_boot", reason=reason, boot_mode=boot_mode)
                if self.phase not in ("reset_release", "usb_reconnect") or "SPI_FAST_FLASH_BOOT" not in boot_mode:
                    raise AcceptanceStop("unexpected ROM boot or boot mode")
            if match := APP.search(line):
                version = match[1].decode("ascii")
                self.app = self.record("bench_application", firmware=version)
                if self.phase not in ("reset_release", "usb_reconnect") or version != "0.1.0-bench":
                    raise AcceptanceStop("unexpected application boot or version")
            frame = ORIGINAL_PARSE(line)
            if frame is None and line.startswith(b"BRAVION_HB"):
                raise AcceptanceStop("malformed live heartbeat")
            return frame

    def event(self, kind, now, **data):
        with self.lock:
            self.synchronize()
            if kind == "connected":
                self.state = "waiting"
                self.connected = now
            elif kind == "disconnected":
                self.state = "offline"
                self.disconnected = now
            elif kind == "stale_heartbeat":
                self.state = "stale"
            if kind in ("connected", "disconnected", "stale_heartbeat", "waiting_for_uart", "missing_heartbeat",
                        "sequence_gap", "duplicate", "out_of_order", "uptime_regression_pending", "ignored_uart_input"):
                self.record(kind, reader_monotonic_ns=now, **data)
            if kind == "disconnected":
                if self.phase != "usb_disconnect" or self.offline_checkpoint:
                    raise AcceptanceStop("unplanned or repeated serial disconnect")
                self.maybe_offline()
            elif kind == "connected" and self.open_count > 1:
                if self.phase != "usb_reconnect" or self.open_count != 2:
                    raise AcceptanceStop("unplanned or repeated serial reconnect")
                self.record("uart_reopened", usb_observed_present_ns=self.usb_added, connected_ns=now)
            elif kind == "stale_heartbeat":
                if (self.phase != "reset_hold" or self.held_stale or identity(self.usb) != "10c4:ea60"
                        or not self.link.is_symlink()):
                    raise AcceptanceStop("unplanned stale event or loss of USB during RESET")
                self.held_stale = True
                self.record("stale_checkpoint", usb_bridge_present=True, stable_link_present=True,
                            last_valid_heartbeat_ns=self.last_heartbeat, stale_ns=now,
                            detection_from_last_frame_ns=now - self.last_heartbeat,
                            configured_timeout_ns=reader.STALE_NS)
                self.advance_phase("reset_release")
            elif kind in ("missing_heartbeat", "sequence_gap", "duplicate", "out_of_order"):
                raise AcceptanceStop(f"unexpected reader event: {kind}")
            elif kind == "waiting_for_uart" and self.phase not in ("usb_disconnect", "usb_reconnect"):
                raise AcceptanceStop("unexpected wait for UART")
            elif kind in ("first", "in_order", "unexpected_reboot"):
                self.accept_frame(kind, now, data)
                if self.completion_ready:
                    raise AcceptanceComplete

    def accept_frame(self, kind, now, data):
        previous = self.last_frame
        previous_ns = self.last_heartbeat
        sequence = data["sequence"]
        uptime = data["uptime_ms"]
        recovery_window = self.phase in ("reset_release", "usb_reconnect")
        if kind == "unexpected_reboot":
            if not recovery_window or self.count or previous is None or uptime >= previous["uptime_ms"]:
                raise AcceptanceStop("unplanned reboot or invalid new heartbeat generation")
            if self.phase == "reset_release" and (sequence != 0 or self.boot is None or self.app is None):
                raise AcceptanceStop("RESET recovery lacks expected normal boot and sequence zero")
            if self.phase == "usb_reconnect" and (self.open_count != 2 or self.usb_added is None):
                raise AcceptanceStop("recovery did not follow verified USB attachment")
        elif recovery_window and not self.count:
            raise AcceptanceStop("new heartbeat generation was not detected")
        elif self.held_stale and self.phase == "reset_hold":
            raise AcceptanceStop("heartbeat returned before the RESET release window")
        if previous is not None and kind == "in_order":
            if not 4500 <= uptime - previous["uptime_ms"] <= 5500 or now <= previous_ns:
                raise AcceptanceStop("heartbeat timing outside the accepted range")
        self.state = "online"
        self.last_frame = data
        self.last_heartbeat = now
        self.count += 1
        self.record(kind, reader_monotonic_ns=now, protocol_version=1, **data)
        if kind == "unexpected_reboot":
            origin = self.boot if self.phase == "reset_release" else self.usb_added
            self.record("online_recovery", heartbeat_ns=now, previous_sequence=previous["sequence"],
                        previous_uptime_ms=previous["uptime_ms"], new_sequence=sequence,
                        new_uptime_ms=uptime, recovery_reference_ns=origin,
                        recovery_latency_ns=now - origin)
        if self.phase == "baseline" and self.count == 2:
            self.record("baseline_checkpoint", valid_frames=self.count, stale_timeout_ns=reader.STALE_NS)
            self.advance_phase("reset_hold")
        if recovery_window and self.count == 12:
            self.record("recovery_checkpoint", valid_frames=self.count)
            if self.phase == "usb_reconnect":
                self.completion_ready = True

    def observe(self):
        def stop(signum, _frame):
            if signum == signal.SIGINT:
                raise KeyboardInterrupt
            reason = self.watcher_error if signum == signal.SIGUSR1 else "observation ended before completion"
            raise AcceptanceStop(reason)

        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGALRM, signal.SIGUSR1):
            signal.signal(signum, stop)
        signal.alarm(720)
        (self.run / "pid").write_text(f"{os.getpid()}\n", encoding="ascii")
        reader.open_uart = self.open
        reader.parse_frame = self.parse
        reader.emit = self.event
        self.record("observation_started", stale_timeout_ns=reader.STALE_NS, usb_bridge_present=True)
        self.thread.start()
        exit_code = 1
        try:
            reader.run(self.link)
        except AcceptanceComplete:
            exit_code = 0
        except KeyboardInterrupt:
            self.record("acceptance_stop", reason="observation stopped before completion")
        except AcceptanceStop as error:
            self.record("acceptance_stop", reason=str(error))
        except (OSError, ValueError, subprocess.SubprocessError):
            self.record("acceptance_stop", reason="unexpected host or serial exception")
        finally:
            signal.alarm(0)
            self.quit.set()
            self.thread.join()
            (self.run / "pid").unlink(missing_ok=True)
            self.record("stopped", acceptance_exit_code=exit_code)
        return exit_code


if __name__ == "__main__":
    run_dir = Path(sys.argv[1])
    with (run_dir / "uart-sanitized.jsonl").open("x", encoding="utf-8", buffering=1) as sink:
        try:
            raise SystemExit(Observation(run_dir, sink).observe())
        except AcceptanceStop as error:
            raise SystemExit(str(error)) from None


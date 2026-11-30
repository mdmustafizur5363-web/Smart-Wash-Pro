"""Run a synthetic kiosk page under headless Cage and record safe startup events."""

import argparse
from contextlib import suppress
import importlib
import json
import os
from pathlib import Path
import signal
import socket
import stat
import sys
import time


ERROR_NAMES = {"TimeoutError", "PermissionError", "FileNotFoundError", "KeyError", "OSError",
               "BrokenPipeError", "ConnectionError", "ValueError", "ModuleNotFoundError",
               "CalledProcessError", "TimeoutExpired", "other"}
CATEGORIES = {"seat", "session", "tty", "drm", "renderer", "wayland"}
EVENT_FILE: Path | None = None


def event(stage: str, status: str = "ok", **metadata) -> None:
    if EVENT_FILE is None or not stage.isidentifier() or status not in {"start", "ok", "failed", "skipped"}:
        raise ValueError("Invalid diagnostic event")
    for name, value in metadata.items():
        if ((name == "error" and value in ERROR_NAMES) or (name == "category" and value in CATEGORIES)
            or type(value) in (bool, int) or value is None):
            continue
        raise ValueError("Invalid or unsanitized diagnostic metadata")
    row = {"monotonic_ns": time.monotonic_ns(), "stage": stage, "status": status,
           "pid": os.getpid(), **metadata}
    data = (json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    # Separate processes append small complete records directly; neither the
    # child stdout pipe nor journald is involved.
    fd = os.open(EVENT_FILE, os.O_WRONLY | os.O_APPEND | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600):
            raise PermissionError("Unsafe diagnostic log")
        if os.write(fd, data) != len(data):
            raise OSError("Incomplete diagnostic record")
        os.fsync(fd)
    finally:
        os.close(fd)


def failure(stage: str, error: Exception) -> None:
    # Never emit an exception message, command line, CDP message or environment.
    kind = type(error).__name__
    event(stage, "failed", error=kind if kind in ERROR_NAMES else "other")


def create_event_file(path: Path) -> None:
    """Create the private append-only event log before any process can write to it."""
    global EVENT_FILE
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    os.close(fd)
    EVENT_FILE = path


def valid_row(row) -> bool:
    """Accept only records with the shapes that event() can produce."""
    if not isinstance(row, dict):
        return False
    for name, value in row.items():
        if name == "stage":
            ok = isinstance(value, str) and value.isidentifier()
        elif name == "status":
            ok = value in {"start", "ok", "failed", "skipped"}
        elif name == "error":
            ok = value in ERROR_NAMES
        elif name == "category":
            ok = value in CATEGORIES
        else:
            ok = isinstance(name, str) and name.isidentifier() and (type(value) in (bool, int) or value is None)
        if not ok:
            return False
    return {"stage", "status", "monotonic_ns", "pid"} <= row.keys()


def read_events(path: Path) -> list[dict]:
    """Read sanitized records, ignoring a torn final line from a killed writer."""
    rows = []
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1 << 20:
            raise PermissionError("Unsafe diagnostic log")
        for raw in stream.read().splitlines():
            try:
                row = json.loads(raw.decode("ascii"))
            except (UnicodeDecodeError, ValueError):
                continue
            if valid_row(row):
                rows.append(row)
    return rows


def summarize(path: Path) -> int:
    """Print sanitized events with milliseconds relative to the first record."""
    rows = read_events(path)
    origin = rows[0]["monotonic_ns"] if rows else 0
    for row in rows:
        entry = {key: value for key, value in row.items() if key != "monotonic_ns"}
        entry["t_ms"] = (row["monotonic_ns"] - origin) // 1_000_000
        print("BRAVION_PROBE " + json.dumps(entry, sort_keys=True, separators=(",", ":")), flush=True)
    print(f"BRAVION_PROBE_SUMMARY records={len(rows)}", flush=True)
    return 0 if rows else 1


def instrument_launcher(config):
    """Run candidate main with observations at process and enrollment boundaries."""
    global EVENT_FILE
    EVENT_FILE = Path(config["events"])
    event("launcher_python_enter")
    sys.path.insert(0, str(Path(config["candidate"]) / "scripts"))
    try:
        launcher = importlib.import_module("start_shutdown_kiosk")
    except Exception as error:
        failure("import_failed", error)
        raise SystemExit(1) from None
    launcher.ORIGIN = config["origin"]
    launcher.PROFILE = Path(config["profile"])
    chromium = {}
    real_load = launcher.load_credential
    real_spawn = launcher.start_chromium
    real_exec = os.execv
    real_wait = os.waitpid
    pipe = launcher.ChromiumPipe

    def load():
        credential = real_load()
        profile = launcher.PROFILE.lstat()
        private = (stat.S_ISDIR(profile.st_mode) and profile.st_uid == os.geteuid()
                   and stat.S_IMODE(profile.st_mode) == 0o700)
        event("credential_and_profile", "ok" if credential is not None and private else "failed",
              credential_available=credential is not None, profile_private=private)
        return credential

    def spawn(arguments):
        event("chromium_spawn", "start")
        if config["fail_enrollment"]:
            arguments = [*arguments[:-1], config["origin"] + "/fixture-other"]
        try:
            pid, command, result = real_spawn(arguments)
        except Exception as error:
            failure("chromium_spawn_failed", error)
            raise
        chromium.update(pid=pid, command=command, result=result)
        event("chromium_spawn", child_pid=pid)
        return pid, command, result

    def inspect_pipe():
        path = Path(f"/proc/{chromium['pid']}")
        def matches(child_fd, local_fd):
            try:
                remote = (path / "fd" / str(child_fd)).stat()
                local = os.fstat(local_fd)
            except OSError:
                return False
            return stat.S_ISFIFO(remote.st_mode) and (remote.st_dev, remote.st_ino) == (local.st_dev, local.st_ino)
        try:
            fields = (path / "environ").read_bytes().split(b"\0")
            key_path_passed = any(s.startswith(b"CREDENTIALS_DIRECTORY=") for s in fields)
        except OSError:
            key_path_passed = None
        command = matches(3, chromium["command"])
        result = matches(4, chromium["result"])
        ok = command and result and key_path_passed is False
        event("anonymous_descriptors", "ok" if ok else "failed", command_fd3=command,
              result_fd4=result, credential_pointer_in_browser=key_path_passed)

    class DiagnosticPipe(pipe):
        handshaken = False
        target_found = False
        proofs = 0

        def request(self, method, params=None, session=None):
            check_handshake = method == "Target.getTargets" and not self.handshaken
            if check_handshake:
                event("devtools_handshake", "start")
            try:
                reply = super().request(method, params, session)
            except Exception as error:
                if check_handshake:
                    failure("devtools_handshake", error)
                raise
            if check_handshake:
                self.handshaken = True
                event("devtools_handshake")
                inspect_pipe()
                event("tab_discovery", "start")
            if method == "Target.getTargets" and not self.target_found:
                matches = sum(item.get("type") == "page" and item.get("url") == launcher.ORIGIN + launcher.PAGE
                              for item in reply["targetInfos"])
                if matches == 1:
                    self.target_found = True
                    event("tab_discovery", matches=matches)
            return reply

        def send(self, method, params=None, session=None):
            sequence = super().send(method, params, session)
            if (method == "Fetch.continueRequest" and self.proofs < 2
                and any(item.get("name") == launcher.HEADER for item in params.get("headers", ()))):
                self.proofs += 1
                event("proof_injected", count=self.proofs)
            return sequence

        def enroll(self, origin):
            event("tab_enrollment", "start")
            delay = config["delay_enrollment"]
            if delay:
                event("fixture_enrollment_delay", "start", seconds=delay)
                time.sleep(delay)
                event("fixture_enrollment_delay", seconds=delay)
            try:
                enrolled = super().enroll(origin)
            except Exception as error:
                if self.handshaken and not self.target_found:
                    failure("tab_discovery", error)
                failure("tab_enrollment", error)
                raise
            event("tab_enrollment")
            return enrolled

    def fallback(*arguments):
        event("plain_browser_fallback", "failed")
        return real_exec(*arguments)

    def reap(pid, options):
        found, status = real_wait(pid, options)
        if found and found == chromium.get("pid"):
            code = os.waitstatus_to_exitcode(status)
            event("chromium_exit", code=code, signal=-code if code < 0 else None)
        return found, status

    launcher.load_credential = load
    launcher.start_chromium = spawn
    launcher.ChromiumPipe = DiagnosticPipe
    os.execv = fallback
    os.waitpid = reap
    try:
        cage_fds = (Path("/proc") / str(os.getppid()) / "fd").iterdir()
        drm = any(os.readlink(fd).startswith("/dev/dri/card") for fd in cage_fds)
    except OSError:
        drm = False
    event("launcher_enter", wayland_display_present=bool(os.environ.get("WAYLAND_DISPLAY")), cage_drm_fd=drm)
    display = os.environ.get("WAYLAND_DISPLAY", "")
    try:
        ready = bool(display and "/" not in display and
                     stat.S_ISSOCK((Path(os.environ["XDG_RUNTIME_DIR"]) / display).lstat().st_mode))
    except (OSError, KeyError):
        ready = False
    event("wayland_socket", "ok" if ready else "failed")
    try:
        launcher.main()
    except SystemExit as error:
        code = error.code if isinstance(error.code, int) else 1
        event("launcher_exit", "failed" if code else "ok", code=code)
        raise
    except Exception as error:
        failure("launcher_failed", error)
        raise SystemExit(1) from None


def descendants(pid: int) -> list[int]:
    """Snapshot live descendant PIDs through /proc/<pid>/task/<tid>/children."""
    found, pending = [], [pid]
    while pending:
        parent = pending.pop()
        try:
            tasks = list((Path("/proc") / str(parent) / "task").iterdir())
        except OSError:
            continue
        for task in tasks:
            try:
                children = [int(item) for item in (task / "children").read_text().split()]
            except (OSError, ValueError):
                continue
            for child in children:
                if child not in found:
                    found.append(child)
                    pending.append(child)
    return found


def signal_all(pids, sig) -> None:
    for pid in pids:
        with suppress(ProcessLookupError, PermissionError):
            os.kill(pid, sig)


def stop_compositor(compositor, observer, tty2: bool, record: bool = True):
    """Stop dbus-run-session, Cage and the kiosk child, then release the output pipe.

    Headless runs own a process group. A tty2 run shares the unit's session and TTY,
    and dbus-run-session exits on SIGTERM without forwarding it, which previously left
    Cage and the launcher holding the pipe while stdout.close() waited on the reader.
    """
    import subprocess

    tree = descendants(compositor.pid) if tty2 else []
    with suppress(ProcessLookupError):
        if tty2:
            signal_all([compositor.pid, *tree], signal.SIGTERM)
        else:
            os.killpg(compositor.pid, signal.SIGTERM)
    deadline = time.monotonic() + 2
    try:
        outer_exit = compositor.wait(timeout=2)
    except subprocess.TimeoutExpired:
        outer_exit = None
    while tty2 and time.monotonic() < deadline and any(Path(f"/proc/{pid}").exists() for pid in tree):
        time.sleep(0.05)
    remaining = [pid for pid in tree if Path(f"/proc/{pid}").exists()]
    if outer_exit is None or remaining:
        if record:
            event("compositor_kill", "start", remaining=len(remaining))
        with suppress(ProcessLookupError):
            if tty2:
                signal_all([compositor.pid, *remaining, *descendants(compositor.pid)], signal.SIGKILL)
            else:
                os.killpg(compositor.pid, signal.SIGKILL)
        if outer_exit is None:
            outer_exit = compositor.wait(timeout=2)
    observer.join(timeout=1)
    # Never close a buffered pipe that a live reader thread holds; the daemon thread
    # ends with the process.
    if not observer.is_alive():
        compositor.stdout.close()
    elif record:
        event("compositor_output_reader", "skipped", alive=True)
    return outer_exit


def run_fixture(candidate: Path, work: Path, browser: str, fail_enrollment: bool,
                tty2: bool = False, systemd_credential: bool = False, delay_enrollment: int = 0) -> int:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import secrets
    import shlex
    import subprocess
    import threading

    entered = time.monotonic()
    work.mkdir(mode=0o700)
    events = work / "events.jsonl"
    create_event_file(events)
    event("fixture_enter", tty2=tty2, fail_enrollment=fail_enrollment, delay_enrollment=delay_enrollment)
    profile = work / "profile"
    xdg = work / "xdg"
    credentials = work / "credentials"
    for directory in (profile, xdg, credentials):
        directory.mkdir(mode=0o700)
    sys.path.insert(0, str(candidate / "scripts"))
    from shutdown_credential import HEADER, KioskCredential

    credential_file = credentials / "shutdown-key"
    if tty2 or systemd_credential:
        credentials = Path(os.environ["CREDENTIALS_DIRECTORY"])
        key = bytes.fromhex((credentials / "shutdown-key").read_text().strip())
        event("synthetic_credential_from_systemd")
    else:
        key = secrets.token_bytes(32)
        credential_file.write_text(key.hex() + "\n")
    if tty2:
        event("tty_probe_enter")
        if os.ttyname(0) != "/dev/tty2" or Path("/sys/class/tty/tty0/active").read_text().strip() != "tty2":
            event("tty_probe_enter", "failed", foreground_tty2=False)
            raise SystemExit("Physical fixture requires foreground tty2")
        if not os.environ.get("XDG_SESSION_ID") or os.environ.get("XDG_RUNTIME_DIR") != f"/run/user/{os.geteuid()}":
            event("tty_probe_enter", "failed", pam_session=False)
            raise SystemExit("Expected a PAM-created Wayland login")
        for address in ("/run/dbus/system_bus_socket", "/run/systemd/private", "/run/systemd/io.systemd.Login"):
            with socket.socket(socket.AF_UNIX) as gate:
                try:
                    gate.connect(address)
                except OSError:
                    pass
                else:
                    event("authorization_isolation", "failed", direct_control_blocked=False)
                    raise SystemExit("Direct host control socket is reachable")
        with socket.socket(socket.AF_INET) as gate:
            if gate.connect_ex(("127.0.0.1", 8080)) == 0:
                event("authorization_isolation", "failed", production_http_blocked=False)
                raise SystemExit("Production HTTP port is reachable")
        event("authorization_isolation", direct_control_blocked=True, production_http_blocked=True,
              netns=Path("/proc/self/ns/net").stat().st_ino)
        command = ["/usr/bin/busctl", "--address=" + os.environ["DBUS_SYSTEM_BUS_ADDRESS"], "--timeout=2s"]
        login = "org.freedesktop.login1"
        event("logind_seat", "start")
        try:
            session = shlex.split(subprocess.check_output(command + [
                "call", login, "/org/freedesktop/login1", login + ".Manager",
                "GetSession", "s", os.environ["XDG_SESSION_ID"]], stderr=subprocess.DEVNULL, text=True))[1]
            def prop(name):
                return subprocess.check_output(command + ["get-property", login, session, login + ".Session", name],
                                               stderr=subprocess.DEVNULL, text=True).strip()
            event("logind_seat", active=prop("Active") == "b true", vt2=prop("VTNr") == "u 2",
                  seat0=prop("Seat").startswith('(so) "seat0"'))
        except (OSError, subprocess.SubprocessError, ValueError, IndexError) as error:
            failure("logind_probe_failed", error)
        event("tty2_pam", foreground=True, pam_session=True, xdgruntime_private=True)
    credential = KioskCredential(key)
    stats = {"page": 0, "authenticated": 0, "denied": 0, "actions": 0}
    probe_path = "/api/v1/system/shutdown/access"
    page = b"""<!doctype html><title>BRAVION isolated kiosk</title>
<script>setInterval(() => fetch('/api/v1/system/shutdown/access', {
  method:'POST',headers:{'X-Bravion-Shutdown-Intent':'kiosk'}
}), 500)</script>"""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format, *_args):
            pass

        def send(self, status, body=b"", content_type="text/plain"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/touchscreen/", "/fixture-other"):
                stats["page"] += 1
                self.send(200, page, "text/html")
            else:
                self.send(404)

        def do_POST(self):
            if self.path != probe_path:
                stats["actions"] += 1
                self.send(405)
                return
            presented = self.headers.get_all(HEADER, [])
            authorized = (len(presented) == 1 and self.headers.get("Origin") == origin
                          and self.headers.get("Sec-Fetch-Site") == "same-origin"
                          and self.headers.get("X-Bravion-Shutdown-Intent") == "kiosk"
                          and credential.accepts(presented[0], origin + probe_path))
            stats["authenticated" if authorized else "denied"] += 1
            self.send(200 if authorized else 403)

    def collect(stream):
        # The instrumented child writes its own records to the private event file.
        # Compositor and browser output is classified here and then discarded.
        while raw := stream.readline(16384):
            if b"Cannot find Xwayland binary" in raw:
                event("cage_notice", xwayland_available=False)
            elif b"Cage " in raw and b"is running on Wayland display" in raw:
                event("cage_wayland_started")
            elif b"Initializing DRM backend" in raw:
                event("cage_drm_initialized")
            elif b"Seat opened" in raw or b"Session is active" in raw:
                event("cage_seat_acquired")
            elif b"[ERROR]" in raw:
                for token, category in ((b"libseat", "seat"), (b"session", "session"), (b"tty", "tty"),
                                        (b"drm", "drm"), (b"renderer", "renderer"),
                                        (b"wayland", "wayland")):
                    if token in raw.lower():
                        event("compositor_diagnostic", category=category)
                        break
            # Untrusted/raw child output is discarded, including browser diagnostics.

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        assert server.server_port not in (8080, 18092)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        # Start with only the environment Cage and Chromium need for an isolated headless display.
        environment = {"PATH": "/usr/bin:/bin", "HOME": str(work), "LANG": "C.UTF-8",
                       "XDG_RUNTIME_DIR": str(xdg), "XDG_SESSION_TYPE": "wayland",
                       "WLR_BACKENDS": "headless", "WLR_RENDERER": "pixman", "WLR_LIBINPUT_NO_DEVICES": "1",
                       "CREDENTIALS_DIRECTORY": str(credentials), "PYTHONDONTWRITEBYTECODE": "1",
                       "BRAVION_PROBE_CONFIG": json.dumps({"candidate": str(candidate),
                                                          "origin": origin, "profile": str(profile),
                                                          "events": str(events),
                                                          "fail_enrollment": fail_enrollment,
                                                          "delay_enrollment": delay_enrollment})}
        if tty2:
            for name in ("WLR_BACKENDS", "WLR_RENDERER", "WLR_LIBINPUT_NO_DEVICES"):
                del environment[name]
            environment.update({name: os.environ[name] for name in
                                ("HOME", "XDG_RUNTIME_DIR", "XDG_SESSION_ID", "DBUS_SYSTEM_BUS_ADDRESS")})
            environment["LIBSEAT_BACKEND"] = "logind"
        child = ([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--launcher"]
                 if browser == "candidate" else
                 ["/usr/bin/chromium", "--ozone-platform=wayland", "--kiosk", "--no-first-run",
                  "--no-default-browser-check", f"--user-data-dir={profile}", origin + "/touchscreen/"])
        if browser == "original":
            del environment["CREDENTIALS_DIRECTORY"]
        try:
            event("compositor_launch", "start", browser_original=browser == "original")
            compositor = subprocess.Popen(
                ["/usr/bin/dbus-run-session", "--", "/usr/bin/cage", "-D", "--", *child],
                env=environment, stdin=None if tty2 else subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, start_new_session=not tty2,
            )
            observer = threading.Thread(target=collect, args=(compositor.stdout,), daemon=True)
            observer.start()
            event("compositor_launch", compositor_pid=compositor.pid)
            exited_naturally = False
            authenticated_seen = False
            try:
                deadline = time.monotonic() + (16 if fail_enrollment else 13) + delay_enrollment
                if tty2:
                    # Leave teardown time inside the diagnostic unit's 20-second RuntimeMaxSec.
                    deadline = min(deadline, entered + 14)
                expected = "denied" if browser == "original" else "authenticated"
                while (compositor.poll() is None and time.monotonic() < deadline
                       and (fail_enrollment or stats[expected] < 2)):
                    if stats["authenticated"] and not authenticated_seen:
                        authenticated_seen = True
                        event("first_authenticated_readiness")
                    time.sleep(0.1)
                exited_naturally = compositor.poll() is not None
                event("fixture_wait_complete", deadline_reached=time.monotonic() >= deadline,
                      natural=exited_naturally)
            finally:
                if not exited_naturally:
                    event("fixture_teardown_requested")
                outer_exit = stop_compositor(compositor, observer, tty2)
            event("compositor_exit", code=outer_exit, natural=exited_naturally)
            event("fixture_access_counts", **stats)
            observed = {}
            for row in read_events(events):
                observed.setdefault((row["stage"], row["status"]), row)
            if fail_enrollment:
                launcher_exit = observed.get(("launcher_exit", "failed"), {})
                passed = (exited_naturally and stats["authenticated"] == 0
                          and ("tab_enrollment", "failed") in observed and launcher_exit.get("code") == 1)
            elif browser == "candidate":
                descriptors = observed.get(("anonymous_descriptors", "ok"), {})
                passed = (stats["authenticated"] >= 2 and descriptors.get("command_fd3") is True
                          and descriptors.get("result_fd4") is True
                          and descriptors.get("credential_pointer_in_browser") is False and not exited_naturally)
            else:
                passed = stats["denied"] >= 2 and stats["authenticated"] == 0
            result = int(not (stats["page"] > 0 and not stats["actions"] and passed))
            event("fixture_result", "ok" if result == 0 else "failed", code=result)
            return result
        finally:
            server.shutdown()
            credential_file.unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--launcher"]:
        instrument_launcher(json.loads(os.environ["BRAVION_PROBE_CONFIG"]))
    elif sys.argv[1:2] == ["--summarize"] and len(sys.argv) == 3:
        if os.geteuid() == 0:
            raise SystemExit("Run the summary as the unprivileged fixture user")
        raise SystemExit(summarize(Path(sys.argv[2])))
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("--candidate", type=Path, required=True)
        parser.add_argument("--work", type=Path, required=True)
        parser.add_argument("--browser", choices=("original", "candidate"), default="candidate")
        parser.add_argument("--fail-enrollment", action="store_true")
        parser.add_argument("--tty2", action="store_true")
        parser.add_argument("--systemd-credential", action="store_true",
                            help="Use LoadCredential from an isolated synthetic fixture unit")
        parser.add_argument("--delay-enrollment", type=int, default=0, choices=range(0, 11), metavar="0-10",
                            help="Headless fault injection: delay tab enrollment by whole seconds")
        args = parser.parse_args()
        if os.geteuid() == 0:
            parser.error("Run as the unprivileged fixture user")
        if args.tty2 and (args.browser != "candidate" or args.fail_enrollment or args.delay_enrollment):
            parser.error("The physical fixture permits one unmodified candidate startup")
        os.umask(0o077)
        work = args.work.resolve()
        try:
            code = run_fixture(args.candidate.resolve(), work, args.browser, args.fail_enrollment,
                               args.tty2, args.systemd_credential, args.delay_enrollment)
        finally:
            # Summarize only an event file created by this invocation.
            if EVENT_FILE is not None:
                summarize(EVENT_FILE)
        raise SystemExit(code)

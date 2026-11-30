"""Exercise systemd's startup ordering on disposable PTYs only."""

import argparse
import json
import os
import pty
import re
import subprocess
import time
from pathlib import Path


CASES = (
    ("exec-post", "exec", "post", True),
    ("exec-no-post", "exec", "none", True),
    ("exec-post-no-hangup", "exec", "post", False),
    ("simple-post", "simple", "post", True),
    ("simple-pre", "simple", "pre", True),
    ("exec-pre", "exec", "pre", True),
)
MAIN = """
import os, signal, time
def hangup(signum, frame):
    print("PTY_HANGUP_SEEN", flush=True)
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)
signal.signal(signal.SIGHUP, hangup)
print("PTY_MAIN_ENTERED", flush=True)
time.sleep(0.55)
print("PTY_MAIN_COMPLETED", flush=True)
"""


def run(argv, **options):
    return subprocess.run(argv, text=True, capture_output=True, timeout=12, **options)


def exercise(label, service_type, phase, hangup, trial):
    master, slave = pty.openpty()
    terminal = os.ttyname(slave)
    if not re.fullmatch(r"/dev/pts/[0-9]+", terminal):
        raise RuntimeError("Fixture refused a non-PTY terminal")
    unit = f"bravion-pty-lifecycle-{os.getpid()}-{label}-{trial}.service"
    args = [
        "/usr/bin/systemd-run", "--wait", f"--unit={unit}",
        "-p", f"Type={service_type}", "-p", "User=admin", "-p", "PAMName=smart-wash-kiosk",
        "-p", "Restart=no", "-p", "TimeoutStartSec=3s", "-p", "RuntimeMaxSec=2s",
        "-p", "TimeoutStopSec=1s", "-p", "StandardInput=tty-fail", "-p", f"TTYPath={terminal}",
        "-p", "TTYReset=yes", "-p", f"TTYVHangup={'yes' if hangup else 'no'}",
        "-p", "TTYVTDisallocate=yes", "-p", "StandardOutput=journal", "-p", "StandardError=journal",
        "-p", "SyslogIdentifier=" + unit.removesuffix(".service"),
    ]
    if phase != "none":
        args += ["-p", f"ExecStart{'Pre' if phase == 'pre' else 'Post'}=+/usr/bin/true"]

    since = str(int(time.time()))
    try:
        result = run([*args, "/usr/bin/python3", "-I", "-S", "-c", MAIN])
        log = run(["/usr/bin/journalctl", "-q", "-t", unit.removesuffix(".service"),
                   "--since", "@" + since, "--no-pager", "-o", "cat"]).stdout
        props = run(["/usr/bin/systemctl", "show", "-p", "ExecMainCode", "-p", "ExecMainStatus",
                     "-p", "Result", "-p", "LoadState", unit]).stdout
        fields = dict(line.split("=", 1) for line in props.splitlines() if "=" in line)
        wait_output = result.stdout + result.stderr
        main = re.search(r"Main processes terminated with:\s*(.+)", wait_output)
        return {
            "case": label, "trial": trial, "tty": terminal, "service_runner_rc": result.returncode,
            "main_exit": main[1] if main else None, "main_code": fields.get("ExecMainCode"),
            "main_status": fields.get("ExecMainStatus"), "result": fields.get("Result"),
            "entered": "PTY_MAIN_ENTERED" in log.splitlines(), "hup_handler": "PTY_HANGUP_SEEN" in log.splitlines(),
            "completed": "PTY_MAIN_COMPLETED" in log.splitlines(),
        }
    finally:
        if run(["/usr/bin/systemctl", "show", "-p", "LoadState", "--value", unit]).stdout.strip() != "not-found":
            run(["/usr/bin/systemctl", "stop", unit])
            run(["/usr/bin/systemctl", "reset-failed", unit])
        os.close(master)
        os.close(slave)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=3, choices=range(1, 9))
    options = parser.parse_args()
    if os.geteuid() != 0 or not Path("/dev/pts").is_dir():
        raise SystemExit("Fixture needs root and devpts")
    for case in CASES:
        for attempt in range(1, options.trials + 1):
            print(json.dumps(exercise(*case, attempt), sort_keys=True), flush=True)

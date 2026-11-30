"""Root-owned poweroff handoff. Install outside the application repository."""

from array import array
from contextlib import suppress
import fcntl
import os
from pathlib import Path
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import time


INHIBIT = Path("/run/bravion-poweroff/inhibit")
SOCKET = Path("/run/smart-wash-shutdown/handoff.sock")
BACKEND = "smart-wash-pro.service"
LOCK = Path("/mnt/bravion-backup/system-config/.bravion-backup.lock")
DEVICE = Path("/dev/mmcblk0p1")
UUID_DEVICE = Path("/dev/disk/by-uuid/bf4141c2-901d-437e-a1cb-2c71eb373228")
SYSTEMCTL = "/usr/bin/systemctl"


def backend_pid() -> int:
    result = subprocess.run([SYSTEMCTL, "show", "--property=MainPID", "--value", BACKEND],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, check=True)
    pid = int(result.stdout)
    if pid <= 1:
        raise OSError("Backend is unavailable")
    return pid


def validate_backup_lock(fd: int, uid: int) -> None:
    held = os.fstat(fd)
    path = LOCK.lstat()
    device = DEVICE.stat()
    uuid_device = UUID_DEVICE.stat()
    if (uid == 0 or not stat.S_ISREG(held.st_mode) or held.st_uid != uid or held.st_nlink != 1
        or stat.S_IMODE(held.st_mode) != 0o600 or (held.st_dev, held.st_ino) != (path.st_dev, path.st_ino)
        or not stat.S_ISBLK(device.st_mode) or not stat.S_ISBLK(uuid_device.st_mode)
        or held.st_dev != device.st_rdev or held.st_dev != uuid_device.st_rdev):
        raise OSError("Invalid backup lock")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def receive_lock(peer: socket.socket) -> int:
    descriptors = array("i")
    message, ancillary, flags, _ = peer.recvmsg(16, socket.CMSG_SPACE(descriptors.itemsize),
                                                socket.MSG_CMSG_CLOEXEC)
    for level, kind, data in ancillary:
        if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
            descriptors.frombytes(data[:len(data) - len(data) % descriptors.itemsize])
    if message == b"lock" and not flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) and len(descriptors) == 1:
        return descriptors[0]
    for fd in descriptors:
        os.close(fd)
    raise OSError("Invalid backup-lock transfer")


def synchronize() -> None:
    subprocess.run(["/usr/bin/sync"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=5, check=True)


def queue_system_poweroff() -> None:
    subprocess.run([SYSTEMCTL, "--no-ask-password", "--no-block", "poweroff"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=True)


def hold_until_shutdown() -> None:
    while True:
        signal.pause()


def coordinate() -> None:
    # The marker is root-owned and boot-local. Both the backup lock path and
    # simulation mutations honor it, even if either process exits.
    marker = os.open(INHIBIT, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.close(marker)
    keep_inhibit = False
    lock = None
    try:
        expected_pid = backend_pid()
        with os.fdopen(os.pidfd_open(expected_pid), "rb") as lifetime, socket.socket(
            socket.AF_UNIX, socket.SOCK_SEQPACKET
        ) as peer:
            peer.settimeout(8)
            peer.connect(str(SOCKET))
            pid, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if pid != expected_pid or uid == 0:
                raise OSError("Unexpected backend identity")
            peer.sendall(b"prepare")
            lock = receive_lock(peer)
            validate_backup_lock(lock, uid)
            peer.sendall(b"held")
            time.sleep(1)
            synchronize()
            peer.sendall(b"verify")
            if peer.recv(32) != b"safe":
                raise OSError("Final backend verification failed")
            validate_backup_lock(lock, uid)
            if backend_pid() != expected_pid or select.select([lifetime], [], [], 0)[0]:
                raise OSError("Backend exited before handoff")
            # Any ambiguous result, including helper death, must leave a
            # durable guard. A definite exec failure is safe to unwind.
            keep_inhibit = True
            try:
                queue_system_poweroff()
            except (FileNotFoundError, PermissionError):
                keep_inhibit = False
                raise
            with suppress(OSError):
                peer.sendall(b"queued")
        hold_until_shutdown()
    finally:
        if lock is not None:
            os.close(lock)
        if not keep_inhibit:
            INHIBIT.unlink()


if __name__ == "__main__":
    try:
        coordinate()
    except (OSError, ValueError, subprocess.SubprocessError):
        print("BRAVION poweroff handoff failed; inspect systemd state and the shutdown inhibit before retrying.",
              file=sys.stderr)
        raise SystemExit(1) from None

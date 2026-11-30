"""Reserve a safe idle system and ask systemd to start the fixed poweroff unit."""

from array import array
import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager, suppress
import os
from pathlib import Path
import socket
import stat
import struct
import subprocess

from sqlalchemy.exc import SQLAlchemyError

from backend.app.core.exceptions import AppError
from backend.app.services.simulation_lifecycle import RunningSimulation
from scripts import bravion_backup


POWER_UNIT = "smart-wash-pro-poweroff.service"
BACKUP_UNITS = {f"bravion-backup@{kind}.service" for kind in ("daily", "weekly", "release")}


HANDOFF_SOCKET = Path("/run/smart-wash-shutdown/handoff.sock")
Verify = Callable[[], Awaitable[None]]
Handoff = Callable[[Verify, int, asyncio.Future[None]], Awaitable[None]]


def systemctl(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["/usr/bin/systemctl", "--no-ask-password", *arguments],
                          capture_output=True, text=True, timeout=8, check=False)


def unit_properties(unit: str, *names: str) -> dict[str, str]:
    result = systemctl("show", *(f"--property={name}" for name in names), unit)
    if result.returncode:
        raise OSError("Cannot read systemd unit state")
    properties = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if not set(names) <= properties.keys():
        raise OSError("Systemd unit state incomplete")
    return properties


@contextmanager
def acquire_backup_guard() -> Iterator[int]:
    with ExitStack() as stack:
        try:
            root = stack.enter_context(bravion_backup.directory(bravion_backup.MOUNT))
            bravion_backup.check_mount(root, bravion_backup.MOUNT, bravion_backup.UUID, bravion_backup.DEVICE)
            config = stack.enter_context(bravion_backup.private_directory(root, "system-config"))
            descriptor = stack.enter_context(bravion_backup.backup_lock(config))
        except bravion_backup.BackupError as error:
            if isinstance(error.__cause__, BlockingIOError):
                raise AppError("BACKUP_ACTIVE", "A backup is running. Wait for it to finish.", 409) from error
            raise AppError("BACKUP_UNAVAILABLE", "Cannot verify the backup storage lock.", 503) from error
        except (OSError, ValueError, KeyError) as error:
            raise AppError("BACKUP_UNAVAILABLE", "Cannot verify the backup storage lock.", 503) from error
        yield descriptor


def check_backup_jobs() -> None:
    try:
        jobs = systemctl("list-jobs", "--plain", "--no-legend", "--no-pager")
        if jobs.returncode:
            raise OSError("Cannot read systemd jobs")
        if any(BACKUP_UNITS.intersection(line.split()) for line in jobs.stdout.splitlines()):
            raise AppError("BACKUP_ACTIVE", "A backup is starting or running. Wait for it to finish.", 409)
        for unit in sorted(BACKUP_UNITS):
            state = unit_properties(unit, "LoadState", "ActiveState")
            if state["LoadState"] != "loaded":
                raise OSError("Backup service not loaded")
            if state["ActiveState"] not in ("inactive", "failed"):
                raise AppError("BACKUP_ACTIVE", "A backup is starting or running. Wait for it to finish.", 409)
    except (OSError, subprocess.SubprocessError) as error:
        raise AppError("BACKUP_UNAVAILABLE", "Cannot verify that backup services are idle.", 503) from error


def queue_poweroff() -> None:
    try:
        result = systemctl("--no-block", "start", POWER_UNIT)
    except subprocess.TimeoutExpired:
        # A late systemd start can only proceed via the live socket below.
        return
    if result.returncode:
        raise OSError("Systemd did not accept the shutdown helper")


def peer_uid(peer: socket.socket) -> int:
    return struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def clear_stale_socket(path: Path) -> None:
    try:
        entry = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(entry.st_mode) or entry.st_uid != os.geteuid():
        raise OSError("Unsafe shutdown handoff path")
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_NONBLOCK) as probe:
        try:
            probe.connect(str(path))
        except ConnectionRefusedError:
            path.unlink()
            return
    raise OSError("A shutdown listener is already active")


async def handoff_poweroff(verify: Verify, descriptor: int, accepted: asyncio.Future[None]) -> None:
    loop = asyncio.get_running_loop()
    parent = HANDOFF_SOCKET.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid()
        or stat.S_IMODE(parent.st_mode) != 0o700):
        raise OSError("Unsafe shutdown runtime directory")
    clear_stale_socket(HANDOFF_SOCKET)
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_NONBLOCK) as listener:
        listener.bind(str(HANDOFF_SOCKET))
        try:
            listener.listen(1)
            async with asyncio.timeout(24):
                await asyncio.to_thread(queue_poweroff)
                peer, _ = await asyncio.wait_for(loop.sock_accept(listener), 4)
                with peer:
                    peer.setblocking(False)
                    if peer_uid(peer) != 0 or await loop.sock_recv(peer, 32) != b"prepare":
                        raise OSError("Invalid systemd handoff peer")
                    await verify()
                    await asyncio.to_thread(check_backup_jobs)
                    if peer.sendmsg([b"lock"], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array("i", [descriptor]))]) != 4:
                        raise OSError("Could not transfer backup lock")
                    if await loop.sock_recv(peer, 32) != b"held":
                        raise OSError("Systemd did not acquire the shutdown guard")
                    accepted.set_result(None)
                    # The helper verifies after sync with the same live backend. A
                    # replacement process cannot satisfy this existing connection.
                    async with asyncio.timeout(10):
                        if await loop.sock_recv(peer, 32) != b"verify":
                            raise OSError("Shutdown was aborted before final verification")
                        await verify()
                        await asyncio.to_thread(check_backup_jobs)
                        await loop.sock_sendall(peer, b"safe")
                        if await loop.sock_recv(peer, 32) != b"queued":
                            raise OSError("Systemd did not confirm the poweroff transaction")
        finally:
            HANDOFF_SOCKET.unlink(missing_ok=True)


class ShutdownCoordinator:
    def __init__(self, running: RunningSimulation, check_database: Callable[[], Awaitable[dict]],
                 backup_guard: Callable[[], AbstractContextManager[int]] = acquire_backup_guard,
                 handoff: Handoff = handoff_poweroff) -> None:
        self._running = running
        self._check_database = check_database
        self._backup_guard = backup_guard
        self._handoff = handoff
        self._pending: asyncio.Task[None] | None = None
        self._closing = False

    @property
    def in_progress(self) -> bool:
        return self._closing or self._pending is not None or bravion_backup.poweroff_inhibited()

    async def request(self) -> None:
        if self.in_progress:
            raise AppError("SHUTDOWN_IN_PROGRESS", "Shutdown is already in progress.", 409)
        accepted = asyncio.get_running_loop().create_future()
        accepted.add_done_callback(self._observe_failure)
        self._pending = asyncio.create_task(self._prepare(accepted))
        await asyncio.shield(accepted)

    @staticmethod
    def _observe_failure(task: asyncio.Future[None]) -> None:
        if not task.cancelled():
            task.exception()

    async def _verify(self) -> None:
        if self._closing:
            raise OSError("Backend is stopping")
        await self._running.runtime.verify_poweroff()
        health = self._running.worker.health
        if (not health.accepting or health.database_available is False or health.degraded or health.retrying
            or any((health.pending_events, health.pending_terminal_outcomes, health.failed_writes,
                    health.failed_events, health.capture_failures, health.dropped_events,
                    health.unconfirmed_terminal_outcomes))):
            raise AppError("PERSISTENCE_UNSAFE", "Washing history has pending or failed writes.", 409)
        try:
            database = await asyncio.wait_for(self._check_database(), 3)
        except (SQLAlchemyError, OSError) as error:
            raise AppError("DATABASE_UNAVAILABLE", "Cannot verify database health.", 503) from error
        if database.get("status") != "connected" or database.get("foreign_keys_enabled") is not True:
            raise AppError("DATABASE_UNAVAILABLE", "Cannot verify database health.", 503)

    async def _prepare(self, accepted: asyncio.Future[None]) -> None:
        runtime = self._running.runtime
        reserved = False
        error = None
        try:
            await runtime.reserve_poweroff()
            reserved = True
            await self._verify()
            with self._backup_guard() as descriptor:
                await self._handoff(self._verify, descriptor, accepted)
        except AppError as incident:
            error = incident
        except (OSError, ValueError, subprocess.SubprocessError):
            error = AppError("SHUTDOWN_UNAVAILABLE", "Could not verify a safe shutdown handoff.", 503)
        finally:
            if reserved:
                await runtime.release_poweroff()
            self._pending = None
            if not accepted.done():
                accepted.set_exception(error or AppError("SHUTDOWN_UNAVAILABLE", "Shutdown was not accepted.", 503))

    async def close(self) -> None:
        self._closing = True
        if self._pending is not None:
            self._pending.cancel()
            with suppress(asyncio.CancelledError):
                await asyncio.shield(self._pending)

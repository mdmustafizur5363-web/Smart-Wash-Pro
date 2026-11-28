"""Bounded asynchronous delivery outside the virtual machine controller."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import asdict, dataclass
from datetime import datetime
from math import isfinite
from typing import Protocol

from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from backend.app.wash_sessions.domain import SessionEvent, SessionStatus, utc_now
from backend.app.wash_sessions.repository import SessionConflict, WriteResult


class SessionWriter(Protocol):
    async def record(self, event: SessionEvent) -> WriteResult: ...


@dataclass(frozen=True, slots=True)
class UnconfirmedTerminal:
    session_id: str | None
    revision: int | None
    status: SessionStatus


@dataclass(frozen=True, slots=True)
class PersistenceHealth:
    database_available: bool | None
    accepting: bool
    capacity: int
    pending_events: int
    pending_terminal_outcomes: int
    failed_writes: int
    failed_events: int
    dropped_events: int
    capture_failures: int
    retrying: bool
    current_attempt: int
    last_success_utc: datetime | None
    last_error_type: str | None
    unconfirmed_terminal_outcomes: int
    last_unconfirmed_terminal: UnconfirmedTerminal | None
    degraded: bool

    def to_dict(self) -> dict:
        values = asdict(self)
        if self.last_success_utc is not None:
            values["last_success_utc"] = self.last_success_utc.isoformat()
        return values


def _duration(value: float, name: str, *, allow_zero: bool = False) -> float:
    if type(value) not in (int, float) or not isfinite(value) or value < 0 or (
        value == 0 and not allow_zero
    ):
        raise ValueError(f"{name} must be a finite {'nonnegative' if allow_zero else 'positive'} duration")
    return float(value)


class SessionPersistenceWorker:
    """One FIFO worker with explicit loss accounting and no database calls in offer()."""

    def __init__(
        self,
        writer: SessionWriter,
        *,
        capacity: int = 64,
        max_attempts: int = 3,
        write_timeout_seconds: float = 6,
        retry_delay_seconds: float = 0.1,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        if type(capacity) is not int or capacity < 1:
            raise ValueError("capacity must be a positive integer")
        if type(max_attempts) is not int or max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        self._writer = writer
        self._queue: asyncio.Queue[SessionEvent] = asyncio.Queue(maxsize=capacity)
        self._max_attempts = max_attempts
        self._write_timeout = _duration(write_timeout_seconds, "write_timeout_seconds")
        self._retry_delay = _duration(retry_delay_seconds, "retry_delay_seconds", allow_zero=True)
        self._sleep = sleep
        self._task: asyncio.Task[None] | None = None
        self._shutdown_task: asyncio.Task[None] | None = None
        self._accepting = True
        self._database_available: bool | None = None
        self._in_flight = False
        self._pending_terminals = 0
        self._failed_writes = 0
        self._failed_events = 0
        self._dropped_events = 0
        self._capture_failures = 0
        self._retrying = False
        self._attempt = 0
        self._last_success: datetime | None = None
        self._last_error: str | None = None
        self._unconfirmed_terminals = 0
        self._last_unconfirmed: UnconfirmedTerminal | None = None

    @property
    def health(self) -> PersistenceHealth:
        return PersistenceHealth(
            database_available=self._database_available,
            accepting=self._accepting,
            capacity=self._queue.maxsize,
            pending_events=self._queue.qsize() + int(self._in_flight),
            pending_terminal_outcomes=self._pending_terminals,
            failed_writes=self._failed_writes,
            failed_events=self._failed_events,
            dropped_events=self._dropped_events,
            capture_failures=self._capture_failures,
            retrying=self._retrying,
            current_attempt=self._attempt,
            last_success_utc=self._last_success,
            last_error_type=self._last_error,
            unconfirmed_terminal_outcomes=self._unconfirmed_terminals,
            last_unconfirmed_terminal=self._last_unconfirmed,
            degraded=self._database_available is False or bool(
                self._failed_events or self._dropped_events or self._capture_failures
            ),
        )

    def offer(self, event: SessionEvent) -> bool:
        if type(event) is not SessionEvent:
            raise ValueError("A typed session event is required")
        if not self._accepting:
            self._drop(event)
            return False
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self._drop(event)
            return False
        if event.status.terminal:
            self._pending_terminals += 1
        return True

    def report_capture_failure(self, error: Exception, terminal: UnconfirmedTerminal | None = None) -> None:
        self._capture_failures += 1
        self._last_error = type(error).__name__
        if terminal is not None:
            self._unconfirmed_terminals += 1
            self._last_unconfirmed = terminal

    def _note_unconfirmed(self, event: SessionEvent) -> None:
        if event.status.terminal:
            self._unconfirmed_terminals += 1
            self._last_unconfirmed = UnconfirmedTerminal(
                str(event.identity.session_id), event.revision, event.status,
            )

    def _drop(self, event: SessionEvent) -> None:
        self._dropped_events += 1
        self._note_unconfirmed(event)

    def start(self) -> None:
        if not self._accepting:
            raise RuntimeError("Cannot start a closed persistence worker")
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def wait_idle(self, *, timeout_seconds: float = 10) -> None:
        async with asyncio.timeout(_duration(timeout_seconds, "timeout_seconds")):
            await self._queue.join()

    async def close(self, *, timeout_seconds: float = 10) -> None:
        """Join a shared drain whose deadline is set by the first caller."""
        timeout = _duration(timeout_seconds, "timeout_seconds")
        if self._shutdown_task is None:
            self._accepting = False
            self._shutdown_task = asyncio.create_task(self._drain_and_stop(timeout))
        await asyncio.shield(self._shutdown_task)

    async def _drain_and_stop(self, timeout: float) -> None:
        task = self._task
        try:
            if task is not None:
                try:
                    with suppress(TimeoutError):
                        await self.wait_idle(timeout_seconds=timeout)
                finally:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
        finally:
            self._task = None
            self._drop_queued()

    def _drop_queued(self) -> None:
        while not self._queue.empty():
            event = self._queue.get_nowait()
            self._drop(event)
            self._pending_terminals -= int(event.status.terminal)
            self._queue.task_done()

    async def _run(self) -> None:
        while True:
            event = await self._queue.get()
            self._in_flight = True
            try:
                await self._persist(event)
            except asyncio.CancelledError:
                self._drop(event)
                raise
            except Exception as error:
                self._last_error = type(error).__name__
                self._failed_events += 1
                self._note_unconfirmed(event)
            finally:
                self._in_flight = False
                self._pending_terminals -= int(event.status.terminal)
                self._retrying = False
                self._attempt = 0
                self._queue.task_done()

    async def _persist(self, event: SessionEvent) -> None:
        for attempt in range(1, self._max_attempts + 1):
            self._attempt = attempt
            try:
                async with asyncio.timeout(self._write_timeout):
                    result = await self._writer.record(event)
                if not isinstance(result, WriteResult) or (
                    event.status.terminal and result == WriteResult.HISTORY_ONLY
                ):
                    raise RuntimeError("Persistence did not confirm the outcome")
            except Exception as error:
                self._failed_writes += 1
                self._last_error = type(error).__name__
                if isinstance(error, (SQLAlchemyError, OSError, TimeoutError)):
                    self._database_available = False
                elif isinstance(error, SessionConflict):
                    self._database_available = True
                retryable = isinstance(error, (OperationalError, SQLAlchemyTimeoutError, OSError, TimeoutError))
                if not retryable or attempt == self._max_attempts:
                    self._failed_events += 1
                    self._note_unconfirmed(event)
                    return
                self._retrying = True
                await self._sleep(self._retry_delay)
            else:
                self._database_available = True
                self._last_success = utc_now()
                return

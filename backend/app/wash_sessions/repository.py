"""Transactional session projection, immutable event history and boot recovery."""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import and_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.database import SessionLocal
from backend.app.machine.wash_program import CustomWashSnapshot
from backend.app.wash_sessions.domain import (
    MAX_SQLITE_INTEGER, EventKind, SessionEvent, SessionStatus, utc_now, utc_timestamp,
)
from backend.app.wash_sessions.models import CustomWashRow, WashingSessionEventRow, WashingSessionRow


MAX_PAGE_SIZE = 100


class SessionConflict(ValueError):
    """The same session or revision was used for incompatible observations."""


class WriteResult(StrEnum):
    APPLIED = "applied"
    DUPLICATE = "duplicate"
    HISTORY_ONLY = "history_only"


@dataclass(frozen=True, slots=True)
class SessionRecord:
    latest: SessionEvent
    created_at_utc: datetime
    updated_at_utc: datetime

    @property
    def session_id(self) -> UUID:
        return self.latest.identity.session_id

    @property
    def status(self) -> SessionStatus:
        return self.latest.status

    def to_dict(self) -> dict:
        terminal = self.latest.terminal_at_utc
        recovered = self.latest.recovered_at_utc
        return {
            **self.latest.to_dict(),
            "terminal_at_utc": terminal.isoformat() if terminal else None,
            "recovered_at_utc": recovered.isoformat() if recovered else None,
            "created_at_utc": self.created_at_utc.isoformat(),
            "updated_at_utc": self.updated_at_utc.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class RecordedEvent:
    event: SessionEvent
    applied: bool

    def to_dict(self) -> dict:
        return {"event": self.event.to_dict(), "applied": self.applied}


def _payload(event: SessionEvent) -> str:
    fields = event.to_dict()
    fields["identity"].pop("custom_wash", None)
    return json.dumps(fields, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _custom_snapshot(custom: CustomWashRow | None) -> CustomWashSnapshot | None:
    if custom is None:
        return None
    return CustomWashSnapshot(custom.resolved_fill_target_percent, custom.manual_fill_target_percent, custom.version)


def _event(row: WashingSessionEventRow, custom: CustomWashRow | None) -> SessionEvent:
    fields = json.loads(row.payload)
    snapshot = _custom_snapshot(custom)
    if snapshot is not None:
        fields["identity"]["custom_wash"] = asdict(snapshot)
    return SessionEvent.from_dict(fields)


def _record(row: WashingSessionRow, current: WashingSessionEventRow, custom: CustomWashRow | None) -> SessionRecord:
    return SessionRecord(_event(current, custom), row.created_at_utc, row.updated_at_utc)


def _key(session_id: UUID) -> str:
    if not isinstance(session_id, UUID):
        raise ValueError("session_id must be a UUID")
    return str(session_id)


def _validate_page(limit: int, offset: int = 0) -> None:
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
    if type(offset) is not int or not 0 <= offset <= MAX_SQLITE_INTEGER:
        raise ValueError("offset must be a nonnegative SQLite integer")


def _project(row: WashingSessionRow, event: SessionEvent, now: datetime) -> None:
    row.status = event.status
    row.revision = event.revision
    row.terminal_at_utc = event.terminal_at_utc
    row.recovered_at_utc = event.recovered_at_utc
    row.updated_at_utc = max(row.updated_at_utc, now)


class WashingSessionRepository:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession] = SessionLocal,
        *,
        clock: Callable[[], datetime] = utc_now,
    ):
        self._sessions = sessions
        self._clock = clock

    async def record(self, event: SessionEvent) -> WriteResult:
        if type(event) is not SessionEvent or event.kind == EventKind.RECOVERED:
            raise ValueError("Expected an observed session event")
        session_id = str(event.identity.session_id)
        payload = _payload(event)
        now = utc_timestamp(self._clock())

        async with self._sessions.begin() as db:
            # Acquire the SQLite writer lock before inspecting either table.
            # Concurrent submissions then see the previous committed revision.
            await db.execute(text("BEGIN IMMEDIATE"))
            row = await db.get(WashingSessionRow, session_id)
            result = WriteResult.APPLIED
            if row is None:
                row = WashingSessionRow(
                    session_id=session_id,
                    schema_version=event.identity.schema_version,
                    mode=event.identity.mode,
                    started_at_utc=event.identity.started_at_utc,
                    created_at_utc=now,
                    updated_at_utc=now,
                )
                _project(row, event, now)
                db.add(row)
                await db.flush()
                if event.identity.custom_wash is not None:
                    db.add(CustomWashRow(session_id=session_id, **asdict(event.identity.custom_wash)))
            else:
                custom = await db.get(CustomWashRow, session_id)
                if _custom_snapshot(custom) != event.identity.custom_wash:
                    raise SessionConflict("Custom wash snapshot cannot change")
                existing = await db.get(WashingSessionEventRow, (session_id, event.revision))
                if existing is not None:
                    if existing.payload == payload:
                        return WriteResult.DUPLICATE
                    raise SessionConflict("Conflicting duplicate session revision")
                current = await db.get(WashingSessionEventRow, (session_id, row.revision))
                assert current is not None
                previous = _event(current, custom)
                if previous.identity != event.identity:
                    raise SessionConflict("Session identity cannot change")
                if event.status.terminal and (row.status.terminal or event.revision < row.revision):
                    raise SessionConflict("Conflicting terminal session outcome")
                if row.status.terminal or event.revision < row.revision:
                    result = WriteResult.HISTORY_ONLY
                else:
                    if (
                        event.active_seconds < previous.active_seconds
                        or event.paused_seconds < previous.paused_seconds
                        or event.shutdown_seconds < previous.shutdown_seconds
                        or event.rinses_completed < previous.rinses_completed
                        or (previous.latest_progress_percent is not None and event.latest_progress_percent is None)
                    ):
                        raise SessionConflict("Newer session event loses recorded progress")
                    _project(row, event, now)

            db.add(WashingSessionEventRow(
                session_id=session_id, revision=event.revision, payload=payload,
                applied=result == WriteResult.APPLIED,
            ))
        return result

    async def get_session(self, session_id: UUID) -> SessionRecord | None:
        session_key = _key(session_id)
        async with self._sessions() as db:
            result = await db.execute(
                self._current_records().where(WashingSessionRow.session_id == session_key)
            )
            row = result.one_or_none()
            return _record(*row) if row is not None else None

    async def list_sessions(
        self, *, status: SessionStatus | None = None, limit: int = 25, offset: int = 0,
    ) -> tuple[SessionRecord, ...]:
        _validate_page(limit, offset)
        if status is not None and not isinstance(status, SessionStatus):
            raise ValueError("status must be a SessionStatus")
        statement = self._current_records()
        if status is not None:
            statement = statement.where(WashingSessionRow.status == status)
        statement = statement.order_by(
            WashingSessionRow.started_at_utc.desc(), WashingSessionRow.session_id.asc(),
        ).limit(limit).offset(offset)
        async with self._sessions() as db:
            return tuple(_record(*row) for row in await db.execute(statement))

    @staticmethod
    def _current_records():
        return select(WashingSessionRow, WashingSessionEventRow, CustomWashRow).join(
            WashingSessionEventRow,
            and_(
                WashingSessionEventRow.session_id == WashingSessionRow.session_id,
                WashingSessionEventRow.revision == WashingSessionRow.revision,
            ),
        ).outerjoin(CustomWashRow, CustomWashRow.session_id == WashingSessionRow.session_id)

    async def list_events(
        self, session_id: UUID, *, limit: int = 25, offset: int = 0,
    ) -> tuple[RecordedEvent, ...]:
        session_key = _key(session_id)
        _validate_page(limit, offset)
        statement = (
            select(WashingSessionEventRow, CustomWashRow)
            .outerjoin(CustomWashRow, CustomWashRow.session_id == WashingSessionEventRow.session_id)
            .where(WashingSessionEventRow.session_id == session_key)
            .order_by(WashingSessionEventRow.revision)
            .limit(limit)
            .offset(offset)
        )
        async with self._sessions() as db:
            result = await db.execute(statement)
            return tuple(RecordedEvent(_event(row, custom), row.applied) for row, custom in result)

    async def reconcile_interrupted(self, *, limit: int = MAX_PAGE_SIZE) -> int:
        """Finalize one boot-only batch. Run before any new controller accepts work."""
        _validate_page(limit)
        now = utc_timestamp(self._clock())
        unfinished = tuple(status for status in SessionStatus if not status.terminal)
        async with self._sessions.begin() as db:
            await db.execute(text("BEGIN IMMEDIATE"))
            result = await db.execute(
                self._current_records().where(WashingSessionRow.status.in_(unfinished))
                .order_by(WashingSessionRow.session_id).limit(limit)
            )
            rows = result.all()
            for row, current, custom in rows:
                recovered = replace(
                    _event(current, custom), revision=row.revision + 1, kind=EventKind.RECOVERED,
                    status=SessionStatus.INTERRUPTED, observed_at_utc=now,
                )
                _project(row, recovered, now)
                db.add(WashingSessionEventRow(
                    session_id=row.session_id, revision=recovered.revision, payload=_payload(recovered),
                    applied=True,
                ))
        return len(rows)

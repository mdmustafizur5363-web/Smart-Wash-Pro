"""Additive SQLAlchemy schema for the SQLite washing session history."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from backend.app.machine.water_management import MAX_CUSTOM_FILL_PERCENT, MIN_CUSTOM_FILL_PERCENT
from backend.app.wash_sessions.domain import MAX_SQLITE_INTEGER, SessionStatus, utc_timestamp


class SessionBase(DeclarativeBase):
    pass


class UTCDateTime(TypeDecorator[datetime]):
    """SQLite text timestamps round-trip timezone awareness and sort in UTC."""

    impl = String(32)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> str | None:
        return utc_timestamp(value).isoformat(timespec="microseconds") if value is not None else None

    def process_result_value(self, value: str | None, dialect) -> datetime | None:
        return utc_timestamp(datetime.fromisoformat(value)) if value is not None else None


class WashingSessionRow(SessionBase):
    __tablename__ = "washing_sessions"
    __table_args__ = (
        CheckConstraint("schema_version = 1", name="ck_washing_session_version"),
        CheckConstraint("mode = 'simulation'", name="ck_washing_session_mode"),
        CheckConstraint("typeof(revision) = 'integer' AND revision >= 1", name="ck_washing_session_revision"),
        CheckConstraint(
            "status IN ('completed', 'cancelled', 'faulted', 'interrupted') "
            f"OR revision < {MAX_SQLITE_INTEGER}",
            name="ck_washing_session_recoverable_revision",
        ),
        CheckConstraint(
            "(status IN ('completed', 'cancelled', 'faulted') AND terminal_at_utc IS NOT NULL) "
            "OR (status NOT IN ('completed', 'cancelled', 'faulted') AND terminal_at_utc IS NULL)",
            name="ck_washing_session_terminal_timestamp",
        ),
        CheckConstraint(
            "(status = 'interrupted' AND recovered_at_utc IS NOT NULL) "
            "OR (status != 'interrupted' AND recovered_at_utc IS NULL)",
            name="ck_washing_session_recovery_timestamp",
        ),
        Index("ix_washing_session_history", "started_at_utc", "session_id"),
        Index("ix_washing_session_status_history", "status", "started_at_utc", "session_id"),
    )

    session_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[SessionStatus] = mapped_column(
        Enum(
            SessionStatus, native_enum=False, create_constraint=True, validate_strings=True,
            values_callable=lambda enum: [item.value for item in enum], name="ck_washing_session_status",
        ),
        nullable=False,
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at_utc: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    terminal_at_utc: Mapped[datetime | None] = mapped_column(UTCDateTime())
    recovered_at_utc: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at_utc: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class WashingSessionEventRow(SessionBase):
    __tablename__ = "washing_session_events"
    __table_args__ = (
        CheckConstraint("typeof(revision) = 'integer' AND revision >= 1", name="ck_washing_event_revision"),
    )

    session_id: Mapped[str] = mapped_column(
        ForeignKey("washing_sessions.session_id"), primary_key=True,
    )
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    applied: Mapped[bool] = mapped_column(
        Boolean(create_constraint=True, name="ck_washing_event_applied"), nullable=False,
    )


class CustomWashRow(SessionBase):
    """Additive metadata. The legacy session event JSON stays readable on rollback."""

    __tablename__ = "washing_session_custom_wash"
    __table_args__ = (
        CheckConstraint("version = 1", name="ck_custom_wash_version"),
        CheckConstraint(
            f"resolved_fill_target_percent BETWEEN {MIN_CUSTOM_FILL_PERCENT} AND {MAX_CUSTOM_FILL_PERCENT}",
            name="ck_custom_wash_fill_range",
        ),
        CheckConstraint(
            "manual_fill_target_percent IS NULL OR manual_fill_target_percent = resolved_fill_target_percent",
            name="ck_custom_wash_manual_match",
        ),
    )

    session_id: Mapped[str] = mapped_column(ForeignKey("washing_sessions.session_id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    resolved_fill_target_percent: Mapped[float] = mapped_column(Float, nullable=False)
    manual_fill_target_percent: Mapped[float | None] = mapped_column(Float)


async def initialize_session_schema(bind: AsyncEngine) -> None:
    """Explicit, additive initialization of these tables on the selected SQLite database."""
    if bind.dialect.name != "sqlite":
        raise ValueError("Washing session schema requires SQLite")
    async with bind.begin() as connection:
        await connection.run_sync(SessionBase.metadata.create_all)

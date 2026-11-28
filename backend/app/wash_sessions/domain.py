"""Immutable, versioned events for the simulation's washing session history."""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from typing import Literal
from uuid import UUID

from backend.app.machine.load_detection import LoadAssessment, LoadCategory
from backend.app.machine.sensors import SensorChannel
from backend.app.machine.wash_program import CustomWashSnapshot, WashingProgram
from backend.app.machine.washing_cycle import ControlPhase, CycleFault, CycleStage, FaultSource


SCHEMA_VERSION = 1
MAX_SQLITE_INTEGER = 2**63 - 1


class SessionStatus(StrEnum):
    PREPARING = "preparing"
    RUNNING = "running"
    PAUSING = "pausing"
    PAUSED = "paused"
    CANCELLING = "cancelling"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAULTED = "faulted"
    INTERRUPTED = "interrupted"

    @property
    def terminal(self) -> bool:
        return self in (self.COMPLETED, self.CANCELLED, self.FAULTED, self.INTERRUPTED)


class EventKind(StrEnum):
    STARTED = "started"
    TRANSITION = "transition"
    RESUMED = "resumed"
    SAMPLE = "sample"
    TERMINATED = "terminated"
    RECOVERED = "recovered"


def utc_timestamp(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Expected a timezone-aware datetime")
    return value.astimezone(UTC)


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class SessionIdentity:
    session_id: UUID
    program: WashingProgram
    load: LoadAssessment
    started_at_utc: datetime
    schema_version: int = SCHEMA_VERSION
    mode: Literal["simulation"] = "simulation"
    custom_wash: CustomWashSnapshot | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.session_id, UUID):
            raise ValueError("session_id must be a UUID")
        if type(self.program) is not WashingProgram or type(self.load) is not LoadAssessment:
            raise ValueError("Session identity requires typed program and load snapshots")
        if self.custom_wash is not None and type(self.custom_wash) is not CustomWashSnapshot:
            raise ValueError("Expected a typed custom wash snapshot")
        # Keep the accepted snapshot readable when live load policy changes.
        load = self.load
        if (
            not isinstance(load.category, LoadCategory)
            or not load.load_accepted
            or type(load.weight_kg) not in (int, float)
            or type(load.capacity_kg) not in (int, float)
            or not 0 < load.weight_kg <= load.capacity_kg < float("inf")
        ):
            raise ValueError("Session load snapshot must describe an accepted load")
        if type(self.schema_version) is not int or self.schema_version != SCHEMA_VERSION:
            raise ValueError("Unsupported washing session schema version")
        if self.mode != "simulation":
            raise ValueError("Washing session history supports simulation only")
        object.__setattr__(self, "started_at_utc", utc_timestamp(self.started_at_utc))

    def to_dict(self) -> dict:
        fields = {
            "session_id": str(self.session_id),
            "program": asdict(self.program),
            "load": asdict(self.load),
            "started_at_utc": self.started_at_utc.isoformat(),
            "schema_version": self.schema_version,
            "mode": self.mode,
        }
        if self.custom_wash is not None:
            fields["custom_wash"] = asdict(self.custom_wash)
        return fields


@dataclass(frozen=True, slots=True)
class SessionFault:
    source: FaultSource
    code: str
    stage: CycleStage
    control_phase: ControlPhase
    elapsed_seconds: int
    simulated_elapsed_seconds: int
    feedback_tick: int
    sensor: SensorChannel | None

    @classmethod
    def from_cycle(cls, fault: CycleFault) -> "SessionFault":
        return cls(
            fault.source, fault.code.value, fault.stage, fault.control_phase,
            fault.elapsed_seconds, fault.simulated_elapsed_seconds, fault.feedback_tick, fault.sensor,
        )

    def __post_init__(self) -> None:
        if (
            not isinstance(self.source, FaultSource)
            or not isinstance(self.stage, CycleStage)
            or not isinstance(self.control_phase, ControlPhase)
            or (self.sensor is not None and not isinstance(self.sensor, SensorChannel))
            or not isinstance(self.code, str)
            or not self.code.isidentifier()
            or len(self.code) > 80
        ):
            raise ValueError("Invalid session fault identity")
        values = (self.elapsed_seconds, self.simulated_elapsed_seconds, self.feedback_tick)
        if any(type(value) is not int or value < 0 for value in values):
            raise ValueError("Fault clocks must be nonnegative integers")
        if not self.elapsed_seconds <= self.simulated_elapsed_seconds <= self.feedback_tick:
            raise ValueError("Inconsistent fault clocks")


@dataclass(frozen=True, slots=True)
class SessionEvent:
    identity: SessionIdentity
    revision: int
    kind: EventKind
    status: SessionStatus
    observed_at_utc: datetime
    stage: CycleStage
    control_phase: ControlPhase
    active_seconds: int
    paused_seconds: int
    shutdown_seconds: int
    rinses_completed: int
    latest_progress_percent: float | None
    fault: SessionFault | None = None

    def __post_init__(self) -> None:
        if type(self.identity) is not SessionIdentity:
            raise ValueError("A typed session identity is required")
        if not all((
            isinstance(self.kind, EventKind),
            isinstance(self.status, SessionStatus),
            isinstance(self.stage, CycleStage),
            isinstance(self.control_phase, ControlPhase),
        )):
            raise ValueError("Invalid session event classification")
        # An unfinished session must have room for a boot recovery event.
        max_revision = MAX_SQLITE_INTEGER if self.status.terminal else MAX_SQLITE_INTEGER - 1
        if type(self.revision) is not int or not 1 <= self.revision <= max_revision:
            raise ValueError("Session revision is outside the supported SQLite range")
        values = (self.active_seconds, self.paused_seconds, self.shutdown_seconds, self.rinses_completed)
        if any(type(value) is not int or value < 0 for value in values):
            raise ValueError("Session durations and rinse count must be nonnegative integers")
        if self.rinses_completed > self.identity.program.rinse_count:
            raise ValueError("Completed rinses exceed the requested rinse count")
        if self.stage == CycleStage.IDLE:
            raise ValueError("Session events require an accepted cycle stage")
        if self.status != SessionStatus.INTERRUPTED:
            if self.control_phase == ControlPhase.PAUSING:
                expected = SessionStatus.PAUSING
            elif self.control_phase != ControlPhase.NONE:
                expected = SessionStatus.CANCELLING
            else:
                expected = None
            if expected is not None and self.status != expected:
                raise ValueError("Session status does not match the control phase")
            if expected is None and self.status in (SessionStatus.PAUSING, SessionStatus.CANCELLING):
                raise ValueError("A shutdown status requires its control phase")
        if self.kind == EventKind.STARTED:
            if (
                self.revision != 1 or self.status != SessionStatus.PREPARING
                or self.stage != CycleStage.WASH_FILL or any(values)
            ):
                raise ValueError("A start event requires revision one and zero simulated progress")
        elif self.revision == 1:
            raise ValueError("Revision one is reserved for the start event")
        if (self.kind == EventKind.RECOVERED) != (self.status == SessionStatus.INTERRUPTED):
            raise ValueError("Interrupted status requires a recovery event")
        if (self.kind == EventKind.TERMINATED) != (
            self.status.terminal and self.status != SessionStatus.INTERRUPTED
        ):
            raise ValueError("Terminal outcome requires a termination event")
        if (self.kind == EventKind.RESUMED) and self.status not in (
            SessionStatus.PREPARING, SessionStatus.RUNNING,
        ):
            raise ValueError("A resume requires an active lifecycle state")

        progress = self.latest_progress_percent
        if progress is not None and (
            type(progress) not in (float, int) or not 0 <= progress <= 100 or not isfinite(progress)
        ):
            raise ValueError("Progress must be a finite percentage")
        if self.status == SessionStatus.COMPLETED:
            if (
                self.stage != CycleStage.COMPLETE
                or self.control_phase != ControlPhase.NONE
                or progress != 100
                or self.rinses_completed != self.identity.program.rinse_count
            ):
                raise ValueError("Completion requires a completed cycle snapshot")
        elif self.stage == CycleStage.COMPLETE or progress == 100:
            raise ValueError("Only completed cycles can report completion")
        if (self.fault is not None) != (self.status == SessionStatus.FAULTED):
            raise ValueError("A fault snapshot is required only for faulted sessions")
        if self.fault is not None:
            if type(self.fault) is not SessionFault or (
                self.fault.stage != self.stage
                or self.fault.elapsed_seconds != self.active_seconds
                or self.fault.simulated_elapsed_seconds
                != self.active_seconds + self.paused_seconds + self.shutdown_seconds
            ):
                raise ValueError("Original fault must match the terminal cycle snapshot")
        observed = utc_timestamp(self.observed_at_utc)
        if self.kind == EventKind.STARTED and observed != self.identity.started_at_utc:
            raise ValueError("The start event must carry the identity's start timestamp")
        object.__setattr__(self, "observed_at_utc", observed)

    @property
    def terminal_at_utc(self) -> datetime | None:
        return self.observed_at_utc if self.kind == EventKind.TERMINATED else None

    @property
    def recovered_at_utc(self) -> datetime | None:
        return self.observed_at_utc if self.kind == EventKind.RECOVERED else None

    def to_dict(self) -> dict:
        return {
            "identity": self.identity.to_dict(),
            "revision": self.revision,
            "kind": self.kind,
            "status": self.status,
            "observed_at_utc": self.observed_at_utc.isoformat(),
            "stage": self.stage,
            "control_phase": self.control_phase,
            "active_seconds": self.active_seconds,
            "paused_seconds": self.paused_seconds,
            "shutdown_seconds": self.shutdown_seconds,
            "rinses_completed": self.rinses_completed,
            "latest_progress_percent": self.latest_progress_percent,
            "fault": asdict(self.fault) if self.fault else None,
        }

    @classmethod
    def from_dict(cls, value: dict) -> "SessionEvent":
        fields = dict(value)
        identity = dict(fields.pop("identity"))
        load = dict(identity.pop("load"))
        load["category"] = LoadCategory(load["category"])
        identity["load"] = LoadAssessment(**load)
        identity["program"] = WashingProgram(**identity["program"])
        if "custom_wash" in identity:
            identity["custom_wash"] = CustomWashSnapshot(**identity["custom_wash"])
        identity["session_id"] = UUID(identity["session_id"])
        identity["started_at_utc"] = datetime.fromisoformat(identity["started_at_utc"])
        fault = fields.pop("fault")
        if fault is not None:
            fault = dict(fault)
            fault["source"] = FaultSource(fault["source"])
            fault["stage"] = CycleStage(fault["stage"])
            fault["control_phase"] = ControlPhase(fault["control_phase"])
            if fault["sensor"] is not None:
                fault["sensor"] = SensorChannel(fault["sensor"])
        fields["kind"] = EventKind(fields["kind"])
        fields["status"] = SessionStatus(fields["status"])
        fields["stage"] = CycleStage(fields["stage"])
        fields["control_phase"] = ControlPhase(fields["control_phase"])
        fields["observed_at_utc"] = datetime.fromisoformat(fields["observed_at_utc"])
        return cls(identity=SessionIdentity(**identity), fault=SessionFault(**fault) if fault else None, **fields)

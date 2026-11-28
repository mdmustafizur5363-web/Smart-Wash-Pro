"""Observe accepted controller commands and ticks without awaiting persistence."""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid4

from backend.app.machine.cycle_progress import CycleProgress
from backend.app.machine.load_detection import assess_load
from backend.app.machine.safety import SafetyStatus
from backend.app.machine.states import MachineState
from backend.app.machine.wash_program import CustomWashSnapshot, WashingProgram
from backend.app.machine.washing_cycle import ControlPhase, CycleStatus, WashingCycleEngine
from backend.app.wash_sessions.domain import (
    EventKind, SessionEvent, SessionFault, SessionIdentity, SessionStatus, utc_now, utc_timestamp,
)
from backend.app.wash_sessions.worker import SessionPersistenceWorker, UnconfirmedTerminal


_OUTCOMES = {
    MachineState.COMPLETED: SessionStatus.COMPLETED,
    MachineState.CANCELLED: SessionStatus.CANCELLED,
    MachineState.FAULT: SessionStatus.FAULTED,
}
_LIFECYCLE = {
    MachineState.PREPARING: SessionStatus.PREPARING,
    MachineState.RUNNING: SessionStatus.RUNNING,
    MachineState.PAUSED: SessionStatus.PAUSED,
}


def _session_status(status: CycleStatus) -> SessionStatus:
    if status.state in _OUTCOMES:
        return _OUTCOMES[status.state]
    if status.control_phase == ControlPhase.PAUSING:
        return SessionStatus.PAUSING
    if status.control_phase != ControlPhase.NONE:
        return SessionStatus.CANCELLING
    return _LIFECYCLE[status.state]


class RecordedWashingCycle:
    """Synchronous recording boundary for one serialized WashingCycleEngine."""

    def __init__(
        self,
        engine: WashingCycleEngine,
        worker: SessionPersistenceWorker,
        *,
        sample_interval_ticks: int = 5,
        clock: Callable[[], datetime] = utc_now,
        id_factory: Callable[[], UUID] = uuid4,
    ):
        if type(sample_interval_ticks) is not int or sample_interval_ticks < 1:
            raise ValueError("sample_interval_ticks must be a positive integer")
        self._engine = engine
        self._worker = worker
        self._sample_interval = sample_interval_ticks
        self._clock = clock
        self._id_factory = id_factory
        self._clear()

    def _clear(self) -> None:
        self._tracking = False
        self._terminal_seen = False
        self._identity: SessionIdentity | None = None
        self._revision = 0
        self._last_state = None
        self._last_sample_tick = 0
        self._last_progress: float | None = None

    @property
    def session_id(self) -> UUID | None:
        return self._identity.session_id if self._identity else None

    @property
    def status(self) -> CycleStatus:
        return self._engine.status

    @property
    def progress(self) -> CycleProgress:
        return self._engine.progress

    @property
    def safety(self) -> SafetyStatus:
        return self._engine.safety

    def start(self, program: WashingProgram, *, custom_wash: CustomWashSnapshot | None = None) -> CycleStatus:
        if custom_wash is None:
            status = self._engine.start(program)
        else:
            status = self._engine.start(program, fixed_fill_target_percent=custom_wash.resolved_fill_target_percent)
        if status.state == MachineState.PREPARING:
            self._clear()
            self._tracking = True
            try:
                started = utc_timestamp(self._clock())
                self._identity = SessionIdentity(
                    self._id_factory(), program, assess_load(status.readings), started, custom_wash=custom_wash,
                )
            except Exception as error:
                self._worker.report_capture_failure(error)
            else:
                self._observe(status, event_kind=EventKind.STARTED, observed_at=started)
        return status

    def pause(self) -> CycleStatus:
        status = self._engine.pause()
        self._observe(status, event_kind=EventKind.TRANSITION)
        return status

    def resume(self) -> CycleStatus:
        status = self._engine.resume()
        self._observe(status, event_kind=EventKind.RESUMED)
        return status

    def cancel(self) -> CycleStatus:
        status = self._engine.cancel()
        self._observe(status, event_kind=EventKind.TRANSITION)
        return status

    def tick(
        self, *, flow_available: bool = True, heat_available: bool = True,
        speed_change_available: bool = True,
    ) -> CycleStatus:
        status = self._engine.tick(
            flow_available=flow_available, heat_available=heat_available,
            speed_change_available=speed_change_available,
        )
        self._observe(status)
        return status

    def reset(self) -> CycleStatus:
        status = self._engine.reset()
        self._clear()
        return status

    def _observe(
        self, cycle: CycleStatus, *, event_kind: EventKind | None = None,
        observed_at: datetime | None = None,
    ) -> None:
        if not self._tracking or self._terminal_seen:
            return
        outcome = _session_status(cycle)
        terminal = outcome.terminal
        signature = (outcome, cycle.stage, cycle.control_phase)
        simulated_tick = cycle.simulated_elapsed_seconds
        changed = signature != self._last_state
        if (
            not terminal and event_kind is None and not changed
            and simulated_tick - self._last_sample_tick < self._sample_interval
        ):
            return
        self._terminal_seen = terminal
        self._last_state = signature
        self._last_sample_tick = simulated_tick
        self._revision += 1
        if self._identity is None:
            if terminal:
                self._worker.report_capture_failure(
                    RuntimeError("Session identity unavailable"),
                    UnconfirmedTerminal(None, None, outcome),
                )
            return

        if terminal:
            kind = EventKind.TERMINATED
        elif event_kind is not None:
            kind = event_kind
        else:
            kind = EventKind.TRANSITION if changed else EventKind.SAMPLE

        try:
            progress = self._engine.progress.overall_progress_percent
            if progress is not None:
                self._last_progress = progress
            self._worker.offer(SessionEvent(
                identity=self._identity,
                revision=self._revision,
                kind=kind,
                status=outcome,
                observed_at_utc=observed_at if observed_at is not None else self._clock(),
                stage=cycle.stage,
                control_phase=cycle.control_phase,
                active_seconds=cycle.elapsed_seconds,
                paused_seconds=cycle.paused_seconds,
                shutdown_seconds=cycle.shutdown_seconds,
                rinses_completed=cycle.rinses_completed,
                latest_progress_percent=self._last_progress,
                fault=SessionFault.from_cycle(cycle.fault) if cycle.fault else None,
            ))
        except Exception as error:
            unconfirmed = UnconfirmedTerminal(str(self._identity.session_id), self._revision, outcome) if terminal else None
            self._worker.report_capture_failure(error, unconfirmed)

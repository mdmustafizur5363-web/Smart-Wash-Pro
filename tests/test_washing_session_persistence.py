import asyncio
import json
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError, TimeoutError as SQLAlchemyTimeoutError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.app.core.database import configure_sqlite
from backend.app.machine.load_detection import LoadCategory, assess_load
from backend.app.machine.sensors import SensorReadings, VirtualSensorEngine
from backend.app.machine.states import MachineState
from backend.app.machine.wash_program import WashingProgram
from backend.app.machine.washing_cycle import ControlPhase, CycleStage, WashingCycleEngine
from backend.app.wash_sessions.domain import EventKind, SessionEvent, SessionIdentity, SessionStatus
from backend.app.wash_sessions.models import initialize_session_schema
from backend.app.wash_sessions.recorder import RecordedWashingCycle
from backend.app.wash_sessions.repository import SessionConflict, WashingSessionRepository, WriteResult
from backend.app.wash_sessions.worker import SessionPersistenceWorker


START = datetime(2026, 1, 2, 10, 0, tzinfo=UTC)
PROGRAM = WashingProgram(
    target_temperature_c=None,
    wash_duration_seconds=2,
    wash_speed_rpm=50,
    rinse_count=1,
    rinse_duration_seconds=1,
    spin_duration_seconds=1,
    spin_speed_rpm=150,
)


def first_event(session=1, observed=START, program=PROGRAM):
    identity = SessionIdentity(
        UUID(int=session), program, assess_load(SensorReadings(weight_kg=5)), observed,
    )
    return SessionEvent(
        identity=identity, revision=1, kind=EventKind.STARTED, status=SessionStatus.PREPARING,
        observed_at_utc=observed, stage=CycleStage.WASH_FILL, control_phase=ControlPhase.NONE,
        active_seconds=0, paused_seconds=0, shutdown_seconds=0, rinses_completed=0,
        latest_progress_percent=0,
    )


def running_event(start, revision=2, elapsed=10, progress=20):
    return replace(
        start, revision=revision, kind=EventKind.TRANSITION, status=SessionStatus.RUNNING,
        stage=CycleStage.WASH_AGITATE, active_seconds=elapsed, latest_progress_percent=progress,
        observed_at_utc=START + timedelta(seconds=revision),
    )


def completed_event(start, revision=3):
    return replace(
        start, revision=revision, kind=EventKind.TERMINATED, status=SessionStatus.COMPLETED,
        stage=CycleStage.COMPLETE, active_seconds=40, rinses_completed=start.identity.program.rinse_count,
        latest_progress_percent=100, observed_at_utc=START + timedelta(seconds=30),
    )


def build_controller(worker, clock=lambda: START, **readings):
    sensors = VirtualSensorEngine()
    readings = {"weight_kg": 5, "door_closed": True, "door_locked": True, **readings}
    sensors.update(**readings)
    return sensors, RecordedWashingCycle(WashingCycleEngine(sensors), worker, clock=clock)


def tick_to(controller, condition):
    for _ in range(300):
        if condition(controller.status):
            return controller.status
        if controller.status.state in (MachineState.FAULT, MachineState.COMPLETED, MachineState.CANCELLED):
            pytest.fail(f"Unexpected terminal state: {controller.status}")
        controller.tick()
    pytest.fail("Simulation exceeded the test tick budget")


@pytest_asyncio.fixture
async def database(tmp_path):
    bind = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'sessions.sqlite'}")
    event.listen(bind.sync_engine, "connect", configure_sqlite)
    try:
        await initialize_session_schema(bind)
        yield WashingSessionRepository(async_sessionmaker(bind, expire_on_commit=False)), bind
    finally:
        await bind.dispose()


@pytest.mark.asyncio
async def test_records_actual_completion_and_split_durations(database):
    repository, _ = database
    offset = timezone(timedelta(hours=6))
    times = (START.astimezone(offset) + timedelta(seconds=tick) for tick in range(300))
    worker = SessionPersistenceWorker(repository)
    worker.start()
    _, cycle = build_controller(worker, clock=lambda: next(times))
    try:
        cycle.start(PROGRAM)
        session = cycle.session_id
        tick_to(cycle, lambda s: s.stage == CycleStage.WASH_AGITATE)
        cycle.tick()
        cycle.pause()
        tick_to(cycle, lambda s: s.state == MachineState.PAUSED)
        for _ in range(2):
            cycle.tick()
        cycle.resume()
        terminal = tick_to(cycle, lambda s: s.state == MachineState.COMPLETED)
        cycle.tick()
        await worker.wait_idle()

        record = await repository.get_session(session)
        assert record.status == SessionStatus.COMPLETED
        latest = record.latest
        assert latest.identity.program == PROGRAM
        assert latest.identity.program.target_temperature_c is None
        assert latest.identity.load.weight_kg == 5
        assert latest.identity.load.category == LoadCategory.MEDIUM
        assert latest.identity.started_at_utc == START
        assert latest.terminal_at_utc.utcoffset() == timedelta(0)
        assert latest.terminal_at_utc > START
        assert latest.active_seconds == terminal.elapsed_seconds
        assert latest.paused_seconds == terminal.paused_seconds == 2
        assert latest.shutdown_seconds == terminal.shutdown_seconds > 0
        assert latest.rinses_completed == PROGRAM.rinse_count
        assert latest.latest_progress_percent == 100
        events = await repository.list_events(session)
        assert events[0].event.kind == EventKind.STARTED
        assert any(item.event.status == SessionStatus.PAUSING for item in events)
        assert any(item.event.status == SessionStatus.PAUSED for item in events)
        assert any(item.event.kind == EventKind.RESUMED for item in events)
        assert sum(item.event.kind == EventKind.TERMINATED for item in events) == 1
        payload = json.loads(json.dumps(record.to_dict(), allow_nan=False))
        assert payload["identity"]["mode"] == "simulation"
        assert payload["identity"]["schema_version"] == 1
        assert payload["identity"]["started_at_utc"].endswith("+00:00")
        assert payload["recovered_at_utc"] is None
        assert json.loads(json.dumps(worker.health.to_dict()))["last_success_utc"].endswith("+00:00")
        with pytest.raises(FrozenInstanceError):
            latest.identity.program.spin_speed_rpm = 900
    finally:
        await worker.close()


@pytest.mark.parametrize("readings", [
    {"weight_kg": 0}, {"weight_kg": 10}, {"door_closed": False}, {"door_locked": False},
])
def test_rejected_start_creates_no_session(readings):
    worker = SessionPersistenceWorker(object())
    _, cycle = build_controller(worker, **readings)
    with pytest.raises(ValueError):
        cycle.start(PROGRAM)
    assert cycle.session_id is None
    assert worker.health.pending_events == 0
    assert cycle.status.state == MachineState.IDLE


def test_faulted_start_and_invalid_program_create_no_session():
    worker = SessionPersistenceWorker(object())
    _, cycle = build_controller(worker, leakage_detected=True)
    with pytest.raises(TypeError):
        cycle.start({})
    assert cycle.start(PROGRAM).state == MachineState.FAULT
    assert cycle.session_id is None
    assert worker.health.pending_events == 0


@pytest.mark.asyncio
async def test_cancel_is_terminal_only_after_actual_shutdown(database):
    repository, _ = database
    worker = SessionPersistenceWorker(repository)
    worker.start()
    _, cycle = build_controller(worker)
    try:
        cycle.start(PROGRAM)
        cycle.tick()
        assert cycle.cancel().control_phase == ControlPhase.CANCELLING_STOP
        session_id = cycle.session_id
        await worker.wait_idle()
        pending = await repository.get_session(session_id)
        assert pending.status == SessionStatus.CANCELLING
        assert pending.latest.terminal_at_utc is None

        terminal = tick_to(cycle, lambda item: item.state == MachineState.CANCELLED)
        await worker.wait_idle()
        record = await repository.get_session(session_id)
        assert record.status == SessionStatus.CANCELLED
        assert record.latest.active_seconds == terminal.elapsed_seconds
        assert record.latest.shutdown_seconds == terminal.shutdown_seconds
        assert record.latest.latest_progress_percent < 100
        assert record.latest.terminal_at_utc is not None
        cycle.reset()
        assert cycle.session_id is None
        assert cycle.status.state == MachineState.IDLE
    finally:
        await worker.close()


@pytest.mark.asyncio
async def test_fault_preserves_original_record_after_secondary_hazard_and_coast(database):
    repository, _ = database
    worker = SessionPersistenceWorker(repository)
    worker.start()
    sensors, cycle = build_controller(worker)
    try:
        cycle.start(PROGRAM)
        tick_to(cycle, lambda item: item.stage == CycleStage.SPIN)
        cycle.tick()
        sensors.update(leakage_detected=True)
        failed = cycle.tick()
        assert failed.state == MachineState.FAULT
        original = failed.fault
        sensors.update(door_locked=False)
        for _ in range(4):
            cycle.tick()
        await worker.wait_idle()

        record = await repository.get_session(cycle.session_id)
        assert record.status == SessionStatus.FAULTED
        latest = record.latest
        assert latest.latest_progress_percent < 100
        assert latest.fault.source == original.source
        assert latest.fault.code == original.code
        assert latest.fault.stage == original.stage
        assert latest.fault.control_phase == original.control_phase
        assert latest.fault.simulated_elapsed_seconds == original.simulated_elapsed_seconds
        assert latest.fault.feedback_tick == original.feedback_tick
        assert sum(item.event.fault is not None for item in await repository.list_events(cycle.session_id)) == 1
        assert len(await repository.list_sessions(status=SessionStatus.FAULTED)) == 1
    finally:
        await worker.close()


@pytest.mark.asyncio
async def test_unique_sessions_after_reset_and_duplicate_start_is_rejected(database):
    repository, _ = database
    worker = SessionPersistenceWorker(repository)
    worker.start()
    sensors, cycle = build_controller(worker)
    try:
        cycle.start(PROGRAM)
        first = cycle.session_id
        with pytest.raises(RuntimeError):
            cycle.start(PROGRAM)
        assert cycle.session_id == first
        cycle.cancel()
        tick_to(cycle, lambda status: status.state == MachineState.CANCELLED)
        cycle.reset()
        sensors.update(door_locked=True, weight_kg=8)
        cycle.start(PROGRAM)
        second = cycle.session_id
        assert first != second
        await worker.wait_idle()
        assert (await repository.get_session(first)).latest.identity.load.weight_kg == 5
        assert (await repository.get_session(second)).latest.identity.load.weight_kg == 8
    finally:
        await worker.close()


@pytest.mark.asyncio
async def test_concurrent_duplicate_delivery_is_atomic(database):
    repository, _ = database
    start = first_event()
    results = await asyncio.gather(repository.record(start), repository.record(start))
    assert sorted(results) == sorted((WriteResult.APPLIED, WriteResult.DUPLICATE))
    assert len(await repository.list_sessions()) == 1
    assert len(await repository.list_events(start.identity.session_id)) == 1


@pytest.mark.asyncio
async def test_late_and_terminal_updates_never_regress_projection(database):
    repository, _ = database
    start = first_event()
    terminal = completed_event(start)
    assert await repository.record(terminal) == WriteResult.APPLIED
    assert await repository.record(start) == WriteResult.HISTORY_ONLY
    subsequent = running_event(start, revision=6)
    assert await repository.record(subsequent) == WriteResult.HISTORY_ONLY
    assert await repository.record(subsequent) == WriteResult.DUPLICATE
    record = await repository.get_session(start.identity.session_id)
    assert record.latest == terminal
    events = await repository.list_events(start.identity.session_id)
    assert [item.event.revision for item in events] == [1, 3, 6]
    assert [item.applied for item in events] == [False, True, False]
    with pytest.raises(SessionConflict, match="terminal"):
        await repository.record(replace(terminal, revision=4))
    assert (await repository.get_session(start.identity.session_id)).latest == terminal


@pytest.mark.asyncio
async def test_conflicting_revision_identity_and_lost_progress_are_detected(database):
    repository, _ = database
    start = first_event()
    current = running_event(start, revision=4, elapsed=13)
    await repository.record(start)
    await repository.record(current)
    old = running_event(start, revision=2)
    assert await repository.record(old) == WriteResult.HISTORY_ONLY
    with pytest.raises(SessionConflict, match="duplicate"):
        await repository.record(replace(old, latest_progress_percent=17))
    with pytest.raises(SessionConflict, match="identity"):
        await repository.record(running_event(first_event(program=replace(PROGRAM, rinse_count=2)), revision=5))
    with pytest.raises(SessionConflict, match="progress"):
        await repository.record(running_event(start, revision=5, elapsed=12))
    with pytest.raises(SessionConflict, match="progress"):
        await repository.record(running_event(start, revision=5, elapsed=14, progress=None))
    with pytest.raises(SessionConflict, match="terminal"):
        await repository.record(completed_event(start))
    assert (await repository.get_session(start.identity.session_id)).latest == current


@pytest.mark.asyncio
async def test_failed_insert_rolls_back_projection_and_retry_is_idempotent(database):
    repository, bind = database
    start = first_event()
    running = running_event(start)
    await repository.record(start)
    async with bind.begin() as db:
        await db.execute(text(
            "CREATE TRIGGER fail_session_event BEFORE INSERT ON washing_session_events "
            "WHEN NEW.revision = 2 BEGIN SELECT RAISE(ABORT, 'injected failure'); END"
        ))
    with pytest.raises(IntegrityError):
        await repository.record(running)
    assert (await repository.get_session(start.identity.session_id)).latest == start
    assert len(await repository.list_events(start.identity.session_id)) == 1
    async with bind.begin() as db:
        await db.execute(text("DROP TRIGGER fail_session_event"))
    assert await repository.record(running) == WriteResult.APPLIED
    assert await repository.record(running) == WriteResult.DUPLICATE
    assert len(await repository.list_events(start.identity.session_id)) == 2


@pytest.mark.asyncio
async def test_recovery_is_bounded_idempotent_and_never_resumes_the_machine(database):
    repository, _ = database
    await repository.record(running_event(first_event(1)))
    await repository.record(first_event(2))
    await repository.record(completed_event(first_event(3)))
    assert await repository.reconcile_interrupted(limit=1) == 1
    assert await repository.reconcile_interrupted(limit=1) == 1
    assert await repository.reconcile_interrupted() == 0
    interrupted = await repository.list_sessions(status=SessionStatus.INTERRUPTED)
    assert [record.session_id for record in interrupted] == [UUID(int=1), UUID(int=2)]
    recovered = interrupted[0]
    assert recovered.latest.terminal_at_utc is None
    assert recovered.latest.recovered_at_utc is not None
    assert recovered.latest.active_seconds == 10
    assert recovered.latest.latest_progress_percent == 20
    assert recovered.latest.rinses_completed == 0
    assert recovered.latest.kind == EventKind.RECOVERED
    assert (await repository.get_session(UUID(int=3))).status == SessionStatus.COMPLETED
    with pytest.raises(SessionConflict, match="terminal"):
        await repository.record(completed_event(first_event(1), revision=6))

    worker = SessionPersistenceWorker(repository)
    _, cycle = build_controller(worker)
    try:
        assert cycle.tick().state == MachineState.IDLE
        assert cycle.session_id is None
        assert worker.health.pending_events == 0
        cycle.start(PROGRAM)
        assert cycle.session_id not in {record.session_id for record in interrupted}
    finally:
        await worker.close()


@pytest.mark.asyncio
async def test_history_is_ordered_filtered_and_paginated(database):
    repository, _ = database
    for item in (4, 2, 3, 1):
        seed = first_event(item, START + timedelta(seconds=item % 2))
        await repository.record(completed_event(seed) if item % 2 else seed)
    assert [r.session_id.int for r in await repository.list_sessions(limit=2)] == [1, 3]
    assert [r.session_id.int for r in await repository.list_sessions(limit=2, offset=2)] == [2, 4]
    filtered = await repository.list_sessions(status=SessionStatus.COMPLETED, limit=1, offset=1)
    assert [r.session_id.int for r in filtered] == [3]
    assert await repository.get_session(UUID(int=999)) is None
    assert await repository.list_events(UUID(int=999)) == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("method,kwargs", [
    ("get_session", {"session_id": "bad"}),
    ("list_sessions", {"limit": 0}), ("list_sessions", {"limit": 101}),
    ("list_sessions", {"limit": True}), ("list_sessions", {"offset": -1}),
    ("list_sessions", {"status": "invented"}),
    ("list_events", {"session_id": UUID(int=1), "offset": 0.5}),
    ("reconcile_interrupted", {"limit": False}),
    ("record", {"event": "bad"}),
])
async def test_invalid_repository_inputs_are_rejected(database, method, kwargs):
    repository, _ = database
    with pytest.raises(ValueError):
        await getattr(repository, method)(**kwargs)


@pytest.mark.parametrize("changes", [
    {"active_seconds": -1}, {"revision": True}, {"latest_progress_percent": float("nan")},
    {"latest_progress_percent": float("inf")}, {"latest_progress_percent": 100},
    {"rinses_completed": 2}, {"observed_at_utc": datetime(2026, 1, 1)},
    {"status": SessionStatus.COMPLETED}, {"control_phase": ControlPhase.PAUSING},
])
def test_invalid_event_values_and_false_completion_are_rejected(changes):
    with pytest.raises(ValueError):
        replace(running_event(first_event()), **changes)


@pytest.mark.asyncio
async def test_schema_creation_is_additive_and_preserves_database_compatibility(database):
    repository, bind = database
    async with bind.begin() as db:
        await db.execute(text("CREATE TABLE existing_app_data (item INTEGER PRIMARY KEY)"))
        await db.execute(text("INSERT INTO existing_app_data (item) VALUES (7)"))
    await repository.record(first_event())
    await initialize_session_schema(bind)
    await initialize_session_schema(bind)
    async with bind.connect() as db:
        assert await db.scalar(text("SELECT item FROM existing_app_data")) == 7
        assert await db.scalar(text("PRAGMA foreign_keys")) == 1
        assert await db.scalar(text("PRAGMA busy_timeout")) == 5000
    assert (await repository.get_session(UUID(int=1))).status == SessionStatus.PREPARING


@pytest.mark.asyncio
async def test_blocked_database_does_not_delay_simulated_safety_shutdown(database):
    repository, _ = database
    entered = asyncio.Event()
    release = asyncio.Event()

    class BlockedWriter:
        async def record(self, item):
            entered.set()
            await release.wait()
            return await repository.record(item)

    worker = SessionPersistenceWorker(BlockedWriter())
    worker.start()
    sensors, cycle = build_controller(worker)
    try:
        cycle.start(PROGRAM)
        await asyncio.wait_for(entered.wait(), timeout=2)
        sensors.update(leakage_detected=True)
        failed = cycle.tick()

        assert failed.state == MachineState.FAULT
        assert failed.fault is not None
        assert worker.health.pending_events == 2
        assert worker.health.pending_terminal_outcomes == 1
        assert worker.health.last_success_utc is None
        release.set()
        await worker.wait_idle()
        assert (await repository.get_session(cycle.session_id)).status == SessionStatus.FAULTED
        assert worker.health.pending_events == worker.health.pending_terminal_outcomes == 0
        assert worker.health.database_available is True
    finally:
        release.set()
        await worker.close()


@pytest.mark.asyncio
async def test_overflow_keeps_pending_work_and_reports_dropped_terminal(database):
    repository, _ = database
    worker = SessionPersistenceWorker(repository, capacity=1)
    sensors, cycle = build_controller(worker)
    cycle.start(PROGRAM)
    sensors.update(leakage_detected=True)
    assert cycle.tick().state == MachineState.FAULT

    health = worker.health
    assert health.pending_events == health.capacity == 1
    assert health.pending_terminal_outcomes == 0
    assert health.dropped_events == health.unconfirmed_terminal_outcomes == 1
    assert health.last_unconfirmed_terminal.session_id == str(cycle.session_id)
    assert health.last_unconfirmed_terminal.status == SessionStatus.FAULTED
    assert health.last_success_utc is None
    assert health.degraded is True
    worker.start()
    try:
        await worker.wait_idle()
        assert (await repository.get_session(cycle.session_id)).status == SessionStatus.PREPARING
        assert worker.health.degraded is True
    finally:
        await worker.close()


@pytest.mark.asyncio
async def test_unavailable_database_has_bounded_retry_and_failed_terminal_report():
    entered_backoff = asyncio.Event()
    release = asyncio.Event()
    attempts = []
    delays = []

    class OfflineWriter:
        async def record(self, item):
            attempts.append(item)
            raise OSError("test database unavailable")

    async def backoff(delay):
        delays.append(delay)
        entered_backoff.set()
        await release.wait()

    terminal = completed_event(first_event())
    worker = SessionPersistenceWorker(OfflineWriter(), max_attempts=3, sleep=backoff)
    worker.start()
    try:
        assert worker.offer(terminal) is True
        await asyncio.wait_for(entered_backoff.wait(), timeout=2)
        assert worker.health.retrying is True
        assert worker.health.current_attempt == 1
        assert worker.health.database_available is False
        release.set()
        await worker.wait_idle()

        health = worker.health
        assert attempts == [terminal] * 3
        assert delays == [0.1, 0.1]
        assert health.failed_writes == 3
        assert health.failed_events == health.unconfirmed_terminal_outcomes == 1
        assert health.pending_events == health.pending_terminal_outcomes == 0
        assert health.last_unconfirmed_terminal.revision == terminal.revision
        assert health.last_error_type == "OSError"
        assert health.last_success_utc is None
        assert health.database_available is False
        assert health.degraded is True
        assert health.retrying is False
    finally:
        release.set()
        await worker.close()


@pytest.mark.asyncio
async def test_retry_after_lost_commit_acknowledgment_persists_exactly_one_event(database):
    repository, _ = database
    outcomes = []

    class LostAcknowledgmentWriter:
        async def record(self, item):
            outcome = await repository.record(item)
            outcomes.append(outcome)
            if len(outcomes) == 1:
                raise OSError("test acknowledgment lost after commit")
            return outcome

    worker = SessionPersistenceWorker(LostAcknowledgmentWriter(), retry_delay_seconds=0)
    worker.start()
    terminal = completed_event(first_event())
    try:
        assert worker.offer(terminal) is True
        await worker.wait_idle()
        assert outcomes == [WriteResult.APPLIED, WriteResult.DUPLICATE]
        assert len(await repository.list_events(terminal.identity.session_id)) == 1
        assert (await repository.get_session(terminal.identity.session_id)).latest == terminal
        assert worker.health.failed_writes == 1
        assert worker.health.unconfirmed_terminal_outcomes == 0
        assert worker.health.last_success_utc is not None
        assert worker.health.database_available is True
        assert worker.health.degraded is False
    finally:
        await worker.close()


@pytest.mark.asyncio
async def test_worker_does_not_retry_conflicting_event(database):
    repository, _ = database
    terminal = completed_event(first_event())
    await repository.record(terminal)
    worker = SessionPersistenceWorker(repository)
    worker.start()
    try:
        worker.offer(replace(terminal, active_seconds=terminal.active_seconds + 1))
        await worker.wait_idle()
        assert worker.health.failed_writes == worker.health.failed_events == 1
        assert worker.health.last_error_type == "SessionConflict"
        assert worker.health.database_available is True
        assert worker.health.unconfirmed_terminal_outcomes == 1
        assert (await repository.get_session(terminal.identity.session_id)).latest == terminal
    finally:
        await worker.close()


@pytest.mark.asyncio
async def test_shutdown_reports_inflight_and_queued_terminal_losses():
    entered = asyncio.Event()
    blocker = asyncio.Event()

    class StalledWriter:
        async def record(self, item):
            entered.set()
            await blocker.wait()

    worker = SessionPersistenceWorker(StalledWriter(), capacity=1)
    first = completed_event(first_event(session=1))
    second = completed_event(first_event(session=2))
    worker.start()
    try:
        assert worker.offer(first)
        await asyncio.wait_for(entered.wait(), timeout=2)
        assert worker.offer(second)
        assert worker.health.pending_terminal_outcomes == worker.health.pending_events == 2
        await worker.close(timeout_seconds=0.01)
        await worker.close()
        assert worker.health.accepting is False
        assert worker.health.pending_terminal_outcomes == worker.health.pending_events == 0
        assert worker.health.dropped_events == worker.health.unconfirmed_terminal_outcomes == 2
        assert worker.health.last_unconfirmed_terminal.session_id == str(second.identity.session_id)
        assert worker.health.last_success_utc is None
        with pytest.raises(RuntimeError):
            worker.start()
    finally:
        blocker.set()
        await worker.close()


def test_capture_failure_does_not_change_controller_fault_behavior():
    worker = SessionPersistenceWorker(object())
    sensors, cycle = build_controller(worker, clock=lambda: datetime(2026, 1, 2))
    assert cycle.start(PROGRAM).state == MachineState.PREPARING
    assert cycle.session_id is None
    sensors.update(leakage_detected=True)
    assert cycle.tick().state == MachineState.FAULT
    assert worker.health.pending_events == 0
    assert worker.health.capture_failures == 2
    assert worker.health.degraded is True
    assert worker.health.unconfirmed_terminal_outcomes == 1
    assert worker.health.last_unconfirmed_terminal.session_id is None
    assert worker.health.last_unconfirmed_terminal.status == SessionStatus.FAULTED


@pytest.mark.asyncio
async def test_history_keeps_original_load_snapshot_after_policy_changes(database, monkeypatch):
    repository, _ = database
    start = first_event()
    await repository.record(start)

    monkeypatch.setattr("backend.app.machine.load_detection.MAX_LOAD_KG", 4.0)
    assert assess_load(SensorReadings(weight_kg=5)).capacity_kg == 4.0
    record = await repository.get_session(start.identity.session_id)
    assert record.latest.identity.load == start.identity.load
    assert record.latest.identity.load.capacity_kg == 9.0


@pytest.mark.asyncio
@pytest.mark.parametrize(("command", "phase"), [
    ("pause", ControlPhase.PAUSING),
    ("cancel", ControlPhase.CANCELLING_STOP),
])
async def test_fault_during_shutdown_persists_original_control_phase(database, command, phase):
    repository, _ = database
    worker = SessionPersistenceWorker(repository)
    worker.start()
    sensors, cycle = build_controller(worker)
    try:
        cycle.start(PROGRAM)
        assert getattr(cycle, command)().control_phase == phase
        sensors.update(leakage_detected=True)
        failed = cycle.tick()
        assert failed.state == MachineState.FAULT
        assert failed.control_phase == ControlPhase.NONE
        assert failed.fault.control_phase == phase
        await worker.wait_idle()
        record = await repository.get_session(cycle.session_id)
        assert record.status == SessionStatus.FAULTED
        assert record.latest.fault.control_phase == phase
        assert record.latest.fault.simulated_elapsed_seconds == failed.simulated_elapsed_seconds
    finally:
        await worker.close()


@pytest.mark.asyncio
async def test_reading_history_health_does_not_tick_and_sampling_uses_simulated_time(database):
    repository, _ = database
    program = replace(PROGRAM, wash_duration_seconds=20)
    worker = SessionPersistenceWorker(repository)
    worker.start()
    _, cycle = build_controller(worker)
    try:
        cycle.start(program)
        status = tick_to(cycle, lambda snapshot: snapshot.stage == CycleStage.WASH_AGITATE)
        for _ in range(10):
            assert cycle.status == status
            assert worker.health.to_dict()["accepting"] is True
        for _ in range(8):
            assert cycle.tick().stage == CycleStage.WASH_AGITATE
        await worker.wait_idle()
        events = [row.event for row in await repository.list_events(cycle.session_id, limit=100)]
        agitation = [event for event in events if event.stage == CycleStage.WASH_AGITATE]
        assert [(event.kind, event.active_seconds - status.elapsed_seconds) for event in agitation] == [
            (EventKind.TRANSITION, 0), (EventKind.SAMPLE, 5),
        ]
    finally:
        await worker.close()


@pytest.mark.asyncio
async def test_sqlite_rejects_nonsimulation_mode_and_invalid_terminal_timestamps(database):
    repository, bind = database
    start = first_event()
    await repository.record(start)
    statements = (
        "UPDATE washing_sessions SET mode = 'physical'",
        "UPDATE washing_sessions SET status = 'completed'",
        "UPDATE washing_sessions SET status = 'interrupted'",
    )
    for statement in statements:
        with pytest.raises(IntegrityError):
            async with bind.begin() as db:
                await db.execute(text(statement))
    assert (await repository.get_session(start.identity.session_id)).latest == start


@pytest.mark.parametrize("changes", [
    {"weight_kg": 0}, {"weight_kg": True}, {"weight_kg": float("nan")},
    {"weight_kg": 10}, {"capacity_kg": float("inf")}, {"capacity_kg": -1},
    {"category": LoadCategory.OVERLOAD}, {"category": "medium"},
])
def test_invalid_stored_load_snapshots_are_rejected(changes):
    identity = first_event().identity
    with pytest.raises(ValueError):
        replace(identity, load=replace(identity.load, **changes))


@pytest.mark.asyncio
async def test_worker_retries_transient_sqlalchemy_pool_timeout(database):
    repository, _ = database
    terminal = completed_event(first_event())
    attempts = []

    class BusyPoolWriter:
        async def record(self, item):
            attempts.append(item)
            if len(attempts) == 1:
                raise SQLAlchemyTimeoutError("test connection pool temporarily exhausted")
            return await repository.record(item)

    worker = SessionPersistenceWorker(BusyPoolWriter(), max_attempts=2, retry_delay_seconds=0)
    worker.start()
    try:
        assert worker.offer(terminal)
        await worker.wait_idle()
        assert attempts == [terminal, terminal]
        assert (await repository.get_session(terminal.identity.session_id)).latest == terminal
        assert worker.health.failed_writes == 1
        assert worker.health.failed_events == worker.health.unconfirmed_terminal_outcomes == 0
        assert worker.health.database_available is True
        assert worker.health.last_success_utc is not None
    finally:
        await worker.close()


@pytest.mark.asyncio
async def test_cancelled_shutdown_waiter_does_not_interrupt_healthy_drain(database):
    repository, _ = database
    terminal = completed_event(first_event())
    entered = asyncio.Event()
    release = asyncio.Event()

    class SlowWriter:
        async def record(self, item):
            entered.set()
            await release.wait()
            return await repository.record(item)

    worker = SessionPersistenceWorker(SlowWriter())
    worker.start()
    try:
        assert worker.offer(terminal)
        await asyncio.wait_for(entered.wait(), timeout=2)
        shutdown = asyncio.create_task(worker.close())
        await asyncio.sleep(0)
        assert worker.health.accepting is False
        shutdown.cancel()
        with pytest.raises(asyncio.CancelledError):
            await shutdown

        assert worker.health.pending_terminal_outcomes == 1
        assert worker.health.unconfirmed_terminal_outcomes == 0
        release.set()
        await asyncio.gather(worker.close(), worker.close())
        assert (await repository.get_session(terminal.identity.session_id)).latest == terminal
        assert worker.health.pending_events == worker.health.dropped_events == 0
        assert worker.health.unconfirmed_terminal_outcomes == 0
    finally:
        release.set()
        await worker.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("method,kwargs", [
    ("list_sessions", {}), ("list_events", {"session_id": UUID(int=1)}),
])
async def test_repository_pagination_rejects_offsets_outside_sqlite_integer_range(database, method, kwargs):
    repository, _ = database
    query = getattr(repository, method)
    assert await query(offset=2**63 - 1, **kwargs) == ()
    with pytest.raises(ValueError, match="offset"):
        await query(offset=2**63, **kwargs)


@pytest.mark.asyncio
async def test_concurrent_terminal_progress_and_independent_session_are_serialized(database):
    repository, _ = database
    start = first_event()
    progress = running_event(start)
    terminal = completed_event(start)
    other = running_event(first_event(2))
    await repository.record(start)

    latest, observation, separate = await asyncio.gather(
        repository.record(terminal), repository.record(progress), repository.record(other),
    )
    assert latest == separate == WriteResult.APPLIED
    assert observation in {WriteResult.APPLIED, WriteResult.HISTORY_ONLY}
    assert (await repository.get_session(start.identity.session_id)).latest == terminal
    assert (await repository.get_session(other.identity.session_id)).latest == other
    assert [row.event for row in await repository.list_events(start.identity.session_id)] == [
        start, progress, terminal,
    ]


@pytest.mark.asyncio
async def test_concurrent_recovery_appends_one_event_to_each_partially_durable_session(database):
    repository, _ = database
    first = running_event(first_event(1), revision=4, elapsed=17)
    second = completed_event(first_event(2), revision=4)
    await repository.record(first)
    await repository.record(second)

    assert sorted(await asyncio.gather(
        repository.reconcile_interrupted(), repository.reconcile_interrupted(),
    )) == [0, 1]
    observations = await repository.list_events(first.identity.session_id)
    assert len(observations) == 2
    assert observations[0].event == first
    recovered = observations[1].event
    assert recovered.revision == 5
    assert recovered.status == SessionStatus.INTERRUPTED
    assert recovered.terminal_at_utc is None
    assert recovered.recovered_at_utc is not None
    assert recovered.active_seconds == first.active_seconds
    assert recovered.latest_progress_percent == first.latest_progress_percent
    assert (await repository.get_session(second.identity.session_id)).latest == second


@pytest.mark.asyncio
async def test_write_timeout_exhaustion_leaves_terminal_unconfirmed():
    attempts = []
    cancelled_attempts = []
    never_ready = asyncio.Event()

    class StalledWriter:
        async def record(self, item):
            attempts.append(item)
            try:
                await never_ready.wait()
            finally:
                cancelled_attempts.append(item)

    terminal = completed_event(first_event())
    worker = SessionPersistenceWorker(
        StalledWriter(), max_attempts=2, write_timeout_seconds=0.01, retry_delay_seconds=0,
    )
    worker.start()
    try:
        assert worker.offer(terminal)
        await worker.wait_idle(timeout_seconds=2)
        assert attempts == cancelled_attempts == [terminal, terminal]
        health = worker.health
        assert health.failed_writes == 2
        assert health.failed_events == health.unconfirmed_terminal_outcomes == 1
        assert health.last_unconfirmed_terminal.session_id == str(terminal.identity.session_id)
        assert health.last_success_utc is None
        assert health.database_available is False
        assert health.degraded is True
    finally:
        await worker.close()


def test_nonterminal_revision_reserves_space_for_sqlite_recovery():
    running = running_event(first_event())
    last_sqlite_integer = 2**63 - 1
    assert replace(running, revision=last_sqlite_integer - 1).revision == last_sqlite_integer - 1
    with pytest.raises(ValueError, match="revision"):
        replace(running, revision=last_sqlite_integer)
    with pytest.raises(ValueError, match="revision"):
        completed_event(running, revision=last_sqlite_integer + 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("table", ["washing_sessions", "washing_session_events"])
async def test_sqlite_rejects_fractional_revisions(database, table):
    repository, bind = database
    event = first_event()
    await repository.record(event)
    with pytest.raises(IntegrityError):
        async with bind.begin() as db:
            await db.execute(text(f"UPDATE {table} SET revision = 1.5"))
    assert (await repository.get_session(event.identity.session_id)).latest == event


@pytest.mark.asyncio
async def test_last_allowed_nonterminal_revision_can_be_reconciled(database):
    repository, _ = database
    running = replace(running_event(first_event()), revision=2**63 - 2)
    assert await repository.record(running) == WriteResult.APPLIED
    assert await repository.reconcile_interrupted() == 1
    record = await repository.get_session(running.identity.session_id)
    assert record.latest.revision == 2**63 - 1
    assert record.status == SessionStatus.INTERRUPTED
    assert record.latest.active_seconds == running.active_seconds
    assert await repository.reconcile_interrupted() == 0

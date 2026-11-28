"""Exercise the simulation boundary without physical hardware or wall-clock cycles."""

import asyncio
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from functools import partial
from itertools import groupby
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.app import main
from backend.app.core.database import configure_sqlite
from backend.app.core.exceptions import AppError
from backend.app.machine.fault_injection import FaultScenario, ResourceFaultEvent, SensorFaultEvent, VirtualResource
from backend.app.machine.load_detection import assess_load
from backend.app.machine.sensors import FeedbackMode, SensorChannel, SensorReadings, VirtualSensorEngine
from backend.app.machine.states import MachineState
from backend.app.machine.wash_program import MAX_CYCLE_TIMEOUT_SECONDS, CustomWashSnapshot, WashingProgram
from backend.app.machine.washing_cycle import ControlPhase, CycleCommand, CycleStage, WashingCycleEngine
from backend.app.services import simulation_lifecycle
from backend.app.services.simulation import (
    PROGRAMS, ConfigureCustom, ControlCommand, SelectProgram, SetLoad, SetupAction, SimulationRuntime,
)
from backend.app.services.simulation_lifecycle import launch_simulation
from backend.app.wash_sessions.domain import EventKind, SessionEvent, SessionIdentity, SessionStatus, utc_now
from backend.app.wash_sessions.models import initialize_session_schema
from backend.app.wash_sessions.repository import SessionConflict, WashingSessionRepository, WriteResult
from backend.app.wash_sessions.worker import SessionPersistenceWorker


PATH = "/api/v1/simulation"
LOCAL = {"base_url": "http://127.0.0.1:8080", "client": ("127.0.0.1", 41412)}


def database(path):
    bind = create_async_engine(f"sqlite+aiosqlite:///{path}")
    event.listen(bind.sync_engine, "connect", configure_sqlite)
    return bind


@pytest.fixture
def app_setup(tmp_path, monkeypatch):
    bind = database(tmp_path / "simulation.sqlite")
    monkeypatch.setattr(main, "engine", bind)
    monkeypatch.setattr(main, "launch_simulation", partial(launch_simulation, auto_tick=False))
    return main.app


@pytest.fixture
def client(app_setup):
    with TestClient(app_setup, **LOCAL) as client:
        yield client


def status(client):
    response = client.get(PATH + "/status")
    assert response.status_code == 200, response.text
    return response.json()


def body(snapshot, action, **fields):
    return {
        "command_id": str(uuid4()), "generation": snapshot["generation"], "revision": snapshot["revision"],
        "action": action, **fields,
    }


def post(client, action, **fields):
    return client.post(PATH + "/commands", json=body(status(client), action, **fields))


def accept(client, action, **fields):
    response = post(client, action, **fields)
    assert response.status_code == 200, response.text
    return response.json()


def ready(client, program="quick-cold", weight=3):
    accept(client, "select_program", program_id=program)
    accept(client, "set_load", weight_kg=weight)
    assert "start" in status(client)["allowed_commands"]


def step(client, until, maximum=500):
    runtime = client.app.state.simulation.runtime
    for _ in range(maximum):
        client.portal.call(runtime.tick)
        current = status(client)
        if until(current):
            return current
        assert current["cycle"]["state"] not in ("completed", "cancelled", "fault"), current["cycle"]
    pytest.fail("Simulation exceeded the test tick budget")


def history_flush(client):
    client.portal.call(client.app.state.simulation.worker.wait_idle)


def test_api_waits_for_lifespan_and_requires_loopback(app_setup):
    assert TestClient(app_setup, **LOCAL).get(PATH + "/status").status_code == 503
    with TestClient(app_setup, **LOCAL) as local:
        assert local.get(PATH + "/status").status_code == 200
        assert local.get(PATH + "/status", headers={"Host": "example.test"}).status_code == 403
        assert local.get(PATH + "/status", headers={"Origin": "https://another.example"}).status_code == 403
        assert local.get(PATH + "/status", headers={"Origin": "http://127.0.0.1:8080"}).status_code == 200


def test_non_loopback_peer_is_rejected(app_setup):
    remote = TestClient(app_setup, base_url="http://127.0.0.1:8080", client=("192.0.2.5", 1234))
    response = remote.get(PATH + "/programs")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "LOOPBACK_REQUIRED"


@pytest.mark.parametrize(("action", "payload"), [
    ("set_load", {"weight_kg": True}),
    ("set_load", {"weight_kg": "3.0"}),
    ("set_load", {"weight_kg": -1}),
    ("set_load", {"weight_kg": 21}),
    ("set_load", {"weight_kg": 3, "door_locked": True}),
    ("start", {"door_closed": True}),
    ("inject_fault", {}),
])
def test_api_rejects_invalid_payloads_and_arbitrary_sensor_writes(client, action, payload):
    response = post(client, action, **payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert status(client)["session_id"] is None


def test_program_setup_validates_capacity_and_publishes_coherent_snapshots(client):
    programs = client.get(PATH + "/programs").json()
    assert set(item["id"] for item in programs) == {"quick-cold", "daily", "delicates"}
    initial = status(client)
    assert initial["mode"] == "simulation"
    assert initial["hardware_connected"] is False
    assert "start" not in initial["allowed_commands"]
    assert post(client, "select_program", program_id="unknown").status_code == 404
    assert post(client, "start").status_code == 409
    accept(client, "select_program", program_id="quick-cold")
    for weight, category in [(0, "empty"), (10, "overload")]:
        accept(client, "set_load", weight_kg=weight)
        observed = status(client)
        assert observed["load"]["category"] == category
        assert "start" not in observed["allowed_commands"]
        assert post(client, "start").status_code == 409
        assert observed["session_id"] is None
    accept(client, "set_load", weight_kg=3.5)
    observed = status(client)
    assert observed["cycle"]["readings"] == observed["safety"]["feedback"]["readings"]
    assert observed["cycle"]["state"] == observed["progress"]["state"]
    assert observed["load"]["weight_kg"] == 3.5
    assert observed["cycle"]["readings"]["door_closed"]
    assert observed["cycle"]["readings"]["door_locked"]
    assert status(client) == observed


def test_duplicate_lost_response_conflict_and_stale_generation(client):
    ready(client)
    pre = status(client)
    request = body(pre, "start")
    accepted = client.post(PATH + "/commands", json=request)
    assert accepted.status_code == 200
    actual = status(client)
    assert actual["session_id"]
    client.portal.call(client.app.state.simulation.runtime.tick)
    duplicate = client.post(PATH + "/commands", json=request)
    assert duplicate.json() == accepted.json()
    assert status(client)["session_id"] == actual["session_id"]
    receipt_url = f'{PATH}/commands/{request["command_id"]}?generation={pre["generation"]}'
    assert client.get(receipt_url).json() == accepted.json()

    conflict = client.post(PATH + "/commands", json={**request, "action": "cancel"})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "COMMAND_CONFLICT"
    stale = client.post(PATH + "/commands", json=body(pre, "cancel", generation=str(uuid4())))
    assert stale.json()["error"]["code"] == "STALE_GENERATION"
    older = client.post(PATH + "/commands", json=body(pre, "cancel"))
    assert older.json()["error"]["code"] == "STALE_SNAPSHOT"
    assert post(client, "set_load", weight_kg=5).status_code == 409
    assert post(client, "select_program", program_id="daily").status_code == 409


@pytest.mark.parametrize("pausing", [False, True])
def test_complete_normal_and_paused_resumed_cycles_have_durable_outcomes(client, pausing):
    ready(client)
    assert accept(client, "start")["state"] == "preparing"
    if pausing:
        accept(client, "pause")
        assert status(client)["cycle"]["control_phase"] == "pausing"
        paused = step(client, lambda result: result["cycle"]["state"] == "paused")
        for _ in range(3):
            client.portal.call(client.app.state.simulation.runtime.tick)
        after_pause = status(client)
        assert after_pause["progress"]["active_elapsed_seconds"] == paused["progress"]["active_elapsed_seconds"]
        assert after_pause["progress"]["paused_elapsed_seconds"] == paused["progress"]["paused_elapsed_seconds"] + 3
        accept(client, "resume")

    finished = step(client, lambda result: result["cycle"]["state"] == "completed")
    assert finished["progress"]["overall_progress_percent"] == 100
    assert finished["progress"]["total_rinses"] == 1
    assert finished["progress"]["rinses_completed"] == 1
    assert not finished["cycle"]["readings"]["door_locked"]
    assert finished["cycle"]["readings"]["spin_speed_rpm"] == 0

    history_flush(client)
    page = client.get(PATH + "/history?status=completed&limit=1").json()
    assert len(page["items"]) == 1
    record = client.get(PATH + "/history/" + finished["session_id"]).json()
    assert record["status"] == "completed"
    assert record["terminal_at_utc"]
    assert record["paused_seconds"] == (3 if pausing else 0)
    assert client.get(PATH + "/history?status=faulted").json()["items"] == []
    assert client.get(PATH + "/history?offset=9223372036854775808").status_code == 422
    assert client.get(PATH + "/history/" + str(uuid4())).status_code == 404
    accept(client, "reset")
    reset = status(client)
    assert reset["session_id"] is None
    assert not reset["load_confirmed"]
    assert "start" not in reset["allowed_commands"]


def test_cancel_progress_and_outcome_follow_actual_safe_shutdown(client):
    ready(client)
    accept(client, "start")
    step(client, lambda result: result["cycle"]["stage"] == "wash_agitate")
    accept(client, "cancel")
    stopping = status(client)
    assert stopping["cycle"]["control_phase"].startswith("cancelling_")
    assert stopping["cycle"]["state"] != "cancelled"
    assert stopping["progress"]["estimate_status"] == "cancelling"
    assert stopping["progress"]["overall_progress_percent"] < 100
    cancelled = step(client, lambda result: result["cycle"]["state"] == "cancelled")
    assert cancelled["cycle"]["readings"]["spin_speed_rpm"] == 0
    assert not cancelled["cycle"]["readings"]["door_locked"]
    history_flush(client)
    persisted = client.get(PATH + "/history/" + cancelled["session_id"]).json()
    assert persisted["status"] == "cancelled"
    assert persisted["shutdown_seconds"] > 0


def fault_runtime(worker):
    sensors = VirtualSensorEngine()
    sensors.update(door_closed=True, door_locked=True)
    scenario = FaultScenario((
        SensorFaultEvent(1, SensorChannel.LEAKAGE, FeedbackMode.LIVE, duration_ticks=2, value=True),
    ))
    return SimulationRuntime(worker, controller=WashingCycleEngine(sensors, fault_scenario=scenario), sensors=sensors)


def test_fault_status_and_persistence_use_the_same_safety_observation(app_setup, monkeypatch):
    monkeypatch.setattr(main, "launch_simulation", partial(launch_simulation, auto_tick=False, make_runtime=fault_runtime))
    with TestClient(app_setup, **LOCAL) as client:
        ready(client)
        accept(client, "start")
        faulted = step(client, lambda result: result["cycle"]["state"] == "fault", maximum=3)
        assert faulted["cycle"]["fault"] == faulted["safety"]["first_fault"]
        assert faulted["cycle"]["fault"]["code"] == "water_leakage"
        assert faulted["progress"]["overall_progress_percent"] is None
        assert not any(faulted["cycle"]["outputs"].values())
        assert "reset" not in faulted["allowed_commands"]
        history_flush(client)
        record = client.get(PATH + "/history/" + faulted["session_id"]).json()
        assert record["status"] == "faulted"
        assert record["fault"]["code"] == faulted["cycle"]["fault"]["code"]


class AcknowledgingWriter:
    async def record(self, observation):
        return WriteResult.APPLIED


def select(runtime, program_id="quick-cold"):
    return SelectProgram(
        action=SetupAction.SELECT_PROGRAM, program_id=program_id, generation=runtime.snapshot.generation,
        revision=runtime.snapshot.revision, command_id=uuid4(),
    )


async def prepare(runtime, weight=3):
    await runtime.execute(select(runtime))
    await runtime.execute(SetLoad(
        action=SetupAction.SET_LOAD, weight_kg=weight, generation=runtime.snapshot.generation,
        revision=runtime.snapshot.revision, command_id=uuid4(),
    ))


def control(runtime, action):
    return ControlCommand(
        action=action, generation=runtime.snapshot.generation,
        revision=runtime.snapshot.revision, command_id=uuid4(),
    )


@pytest.mark.asyncio
async def test_runtime_serializes_competing_commands_and_each_tick_advances_once():
    worker = SessionPersistenceWorker(AcknowledgingWriter())
    worker.start()
    runtime = SimulationRuntime(worker)
    try:
        results = await asyncio.gather(runtime.execute(select(runtime)), runtime.execute(select(runtime, "daily")),
                                       return_exceptions=True)
        assert sum(isinstance(result, AppError) for result in results) == 1
        assert next(result for result in results if isinstance(result, AppError)).code == "STALE_SNAPSHOT"
        await prepare(runtime)
        await runtime.execute(control(runtime, CycleCommand.START))
        initial = runtime.snapshot
        observations = await asyncio.gather(*(runtime.tick() for _ in range(8)))
        assert [item.revision for item in observations] == list(range(initial.revision + 1, initial.revision + 9))
        assert [item.cycle.elapsed_seconds for item in observations] == list(range(1, 9))
        assert all(item.progress.state == item.cycle.state for item in observations)
        assert all(item.cycle.readings == item.safety.feedback.readings for item in observations)
    finally:
        await runtime.shutdown()
        await worker.close()


@pytest.mark.asyncio
async def test_evicted_receipt_cannot_make_old_command_execute_again():
    worker = SessionPersistenceWorker(AcknowledgingWriter())
    runtime = SimulationRuntime(worker, receipt_capacity=1)
    first = select(runtime)
    await runtime.execute(first)
    await runtime.execute(select(runtime, "daily"))
    with pytest.raises(AppError) as missing:
        runtime.receipt(first.command_id, first.generation)
    assert missing.value.code == "RECEIPT_UNAVAILABLE"
    with pytest.raises(AppError) as stale:
        await runtime.execute(first)
    assert stale.value.code == "STALE_SNAPSHOT"
    assert runtime.snapshot.selected_program.id == "daily"
    await worker.close()


@pytest.mark.asyncio
async def test_setup_does_not_manufacture_independent_lock_feedback_for_injected_sensors():
    sensors = VirtualSensorEngine()
    sensors.update(door_closed=True)
    worker = SessionPersistenceWorker(AcknowledgingWriter())
    runtime = SimulationRuntime(worker, sensors=sensors)
    try:
        await prepare(runtime)
        assert not runtime.snapshot.cycle.readings.door_locked
        with pytest.raises(AppError) as rejected:
            await runtime.execute(control(runtime, CycleCommand.START))
        assert rejected.value.code == "COMMAND_UNAVAILABLE"
        assert runtime.snapshot.session_id is None
    finally:
        await runtime.shutdown()
        await worker.close()


@pytest.mark.asyncio
async def test_persistence_outage_and_delayed_write_do_not_suppress_safety():
    entered = asyncio.Event()
    release = asyncio.Event()

    class OfflineWriter:
        async def record(self, observation):
            entered.set()
            await release.wait()
            raise OSError("Synthetic database unavailable")

    worker = SessionPersistenceWorker(OfflineWriter(), max_attempts=2, retry_delay_seconds=0)
    worker.start()
    runtime = fault_runtime(worker)
    try:
        await prepare(runtime)
        await runtime.execute(control(runtime, CycleCommand.START))
        await asyncio.wait_for(entered.wait(), timeout=2)
        faulted = await runtime.tick()
        assert faulted.cycle.state == MachineState.FAULT
        assert faulted.cycle.outputs.active_operations == ()
        assert worker.health.pending_terminal_outcomes == 1
        release.set()
        await worker.wait_idle()
        assert worker.health.database_available is False
        assert worker.health.unconfirmed_terminal_outcomes == 1
        assert worker.health.last_success_utc is None
        assert runtime.snapshot.cycle.fault == faulted.cycle.fault
    finally:
        release.set()
        await runtime.shutdown()
        await worker.close()


@pytest.mark.asyncio
async def test_lifespan_refuses_second_owner_and_records_real_cancel_on_shutdown(tmp_path):
    path = tmp_path / "owner.sqlite"
    bind = database(path)
    second = database(path)
    try:
        async with launch_simulation(bind, auto_tick=False) as running:
            with pytest.raises(RuntimeError, match="one worker"):
                async with launch_simulation(second, auto_tick=False):
                    pytest.fail("Duplicate simulation owner ran")
            await prepare(running.runtime)
            await running.runtime.execute(control(running.runtime, CycleCommand.START))
            await running.runtime.tick()
            session_id = running.runtime.snapshot.session_id
            assert session_id is not None

        snapshot = running.runtime.snapshot
        assert snapshot.accepting_commands is False
        assert snapshot.cycle.state == MachineState.CANCELLED
        assert snapshot.cycle.outputs.active_operations == ()
        async with launch_simulation(second, auto_tick=False) as fresh:
            assert fresh.runtime.snapshot.generation != snapshot.generation
            assert fresh.runtime.snapshot.cycle.state == MachineState.IDLE
            assert (await fresh.history.get_session(session_id)).status == SessionStatus.CANCELLED
    finally:
        await bind.dispose()
        await second.dispose()


@pytest.mark.asyncio
async def test_boot_recovery_preserves_partial_history_and_does_not_restart(tmp_path):
    bind = database(tmp_path / "recovery.sqlite")
    session_id = uuid4()
    await initialize_session_schema(bind)
    repository = WashingSessionRepository(async_sessionmaker(bind, expire_on_commit=False))
    program = PROGRAMS["quick-cold"].program
    observed = utc_now()
    identity = SessionIdentity(session_id, program, assess_load(SensorReadings(weight_kg=3)), observed)
    await repository.record(SessionEvent(
        identity, 7, EventKind.TRANSITION, SessionStatus.RUNNING, observed,
        CycleStage.WASH_AGITATE, ControlPhase.NONE, 14, 1, 0, 0, 37.0,
    ))
    async with launch_simulation(bind, auto_tick=False) as running:
        record = await running.history.get_session(session_id)
        assert record.status == SessionStatus.INTERRUPTED
        assert record.latest.active_seconds == 14
        assert record.latest.latest_progress_percent == 37
        assert record.latest.terminal_at_utc is None
        assert record.latest.recovered_at_utc is not None
        assert (await running.runtime.tick()).cycle.state == MachineState.IDLE
        assert running.runtime.snapshot.session_id is None


@pytest.mark.asyncio
async def test_failed_schema_initialization_releases_ownership_without_running_controller(tmp_path, monkeypatch):
    bind = database(tmp_path / "failure.sqlite")

    async def unavailable(_):
        raise OperationalError("schema", None, OSError("Synthetic error"))

    with monkeypatch.context() as errors:
        errors.setattr(simulation_lifecycle, "initialize_session_schema", unavailable)
        with pytest.raises(RuntimeError, match="initialize simulation persistence"):
            async with launch_simulation(bind, auto_tick=False):
                pytest.fail("Runtime accepted commands after startup failure")
    async with launch_simulation(bind, auto_tick=False) as running:
        assert running.runtime.snapshot.cycle.state == MachineState.IDLE
        async with bind.connect() as connection:
            assert await connection.scalar(text("PRAGMA foreign_keys")) == 1


@pytest.mark.parametrize("foreign_origin", ["https://other.example", "null", "http://127.0.0.1:8123"])
def test_cross_origin_post_cannot_start_a_ready_cycle(client, foreign_origin):
    ready(client)
    snapshot = status(client)
    request = body(snapshot, "start")
    denied = client.post(PATH + "/commands", json=request, headers={"Origin": foreign_origin})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "ORIGIN_REJECTED"
    assert "access-control-allow-origin" not in denied.headers
    assert status(client) == snapshot

    own_origin = LOCAL["base_url"]
    allowed = client.post(PATH + "/commands", json=request, headers={"Origin": own_origin})
    assert allowed.status_code == 200
    assert status(client)["cycle"]["state"] == "preparing"


def test_cross_origin_preflight_does_not_enable_command_submission(client):
    response = client.options(PATH + "/commands", headers={
        "Origin": "https://other.example",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    })
    assert response.status_code == 405
    assert "access-control-allow-origin" not in response.headers


def test_command_revision_remains_usable_after_ticks_but_not_after_another_command(client):
    ready(client)
    observed = status(client)
    client.portal.call(client.app.state.simulation.runtime.tick)
    advanced = status(client)
    assert advanced["revision"] == observed["revision"] + 1
    assert advanced["command_revision"] == observed["command_revision"]
    first = client.post(PATH + "/commands", json=body(observed, "start"))
    assert first.status_code == 200
    competing = client.post(PATH + "/commands", json=body(observed, "pause"))
    assert competing.status_code == 409
    assert competing.json()["error"]["code"] == "STALE_SNAPSHOT"
    assert status(client)["revision"] == first.json()["revision"]


@pytest.mark.asyncio
async def test_cancelled_lifespan_keeps_owner_and_database_alive_until_terminal_drain(tmp_path, monkeypatch):
    path = tmp_path / "interrupted-shutdown.sqlite"
    bind = database(path)
    contender = database(path)
    admitted = asyncio.Event()
    shutdown = asyncio.Event()
    terminal_waiting = asyncio.Event()
    finish_write = asyncio.Event()
    original_record = WashingSessionRepository.record
    running = None
    session_id = None

    async def held_terminal(repository, observation):
        if observation.kind == EventKind.TERMINATED:
            terminal_waiting.set()
            await finish_write.wait()
        return await original_record(repository, observation)

    monkeypatch.setattr(WashingSessionRepository, "record", held_terminal)

    async def serve():
        nonlocal running, session_id
        async with launch_simulation(bind, auto_tick=False) as active:
            running = active
            await prepare(active.runtime)
            await active.runtime.execute(control(active.runtime, CycleCommand.START))
            await active.runtime.tick()
            session_id = active.runtime.snapshot.session_id
            admitted.set()
            await shutdown.wait()

    owner = asyncio.create_task(serve())
    try:
        await asyncio.wait_for(admitted.wait(), timeout=2)
        shutdown.set()
        await asyncio.wait_for(terminal_waiting.wait(), timeout=2)
        owner.cancel()
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(owner), timeout=0.1)
        owner.cancel()
        with pytest.raises(RuntimeError, match="one worker"):
            async with launch_simulation(contender, auto_tick=False):
                pytest.fail("Runtime ownership released during terminal write")
        assert running.runtime.snapshot.accepting_commands is False
        assert running.worker.health.pending_terminal_outcomes == 1
        finish_write.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(owner), timeout=2)

        async with launch_simulation(contender, auto_tick=False) as fresh:
            assert fresh.runtime.snapshot.cycle.state == MachineState.IDLE
            assert (await fresh.history.get_session(session_id)).status == SessionStatus.CANCELLED
    finally:
        finish_write.set()
        shutdown.set()
        await asyncio.gather(owner, return_exceptions=True)
        if running:
            await running.worker.close()
        await bind.dispose()
        await contender.dispose()


def test_start_reports_unconfirmed_empty_and_overloaded_loads_before_accepting(client):
    missing_program = status(client)
    assert missing_program["start_blocker"]["code"] == "PROGRAM_REQUIRED"
    assert "Choose a washing program" in post(client, "start").json()["error"]["message"]

    accept(client, "select_program", program_id="quick-cold")
    assert status(client)["start_blocker"]["code"] == "LOAD_UNCONFIRMED"
    rejected = post(client, "start")
    assert rejected.status_code == 409
    assert "Apply the laundry weight" in rejected.json()["error"]["message"]
    assert not status(client)["cycle"]["readings"]["door_locked"]

    for weight, reason, message in [
        (0, "LOAD_EMPTY", "Enter a laundry weight greater than zero"),
        (11, "LOAD_OVERLOAD", "Reduce the laundry weight"),
    ]:
        accept(client, "set_load", weight_kg=weight)
        blocked = status(client)
        assert blocked["start_blocker"]["code"] == reason
        assert "start" not in blocked["allowed_commands"]
        assert blocked["session_id"] is None
        assert message in post(client, "start").json()["error"]["message"]

    accept(client, "set_load", weight_kg=3.5)
    available = status(client)
    assert available["start_blocker"] is None
    assert "start" in available["allowed_commands"]
    assert available["cycle"]["readings"]["door_closed"]
    assert available["cycle"]["readings"]["door_locked"]
    assert accept(client, "start")["state"] == "preparing"


@pytest.mark.asyncio
@pytest.mark.parametrize("door_closed,door_locked,leakage,reason,message", [
    (False, False, False, "DOOR_OPEN", "simulated door is open"),
    (True, False, False, "DOOR_LOCK_UNCONFIRMED", "lock is not confirmed"),
    (True, True, True, "SAFETY_INTERLOCK", "safety interlock"),
])
async def test_start_explanation_preserves_independent_interlocks(door_closed, door_locked, leakage, reason, message):
    sensors = VirtualSensorEngine()
    sensors.update(door_closed=door_closed, door_locked=door_locked, leakage_detected=leakage)
    worker = SessionPersistenceWorker(AcknowledgingWriter())
    runtime = SimulationRuntime(worker, sensors=sensors)
    try:
        await prepare(runtime)
        assert runtime.snapshot.start_blocker.code == reason
        assert CycleCommand.START not in runtime.snapshot.allowed_commands
        with pytest.raises(AppError, match=message) as rejected:
            await runtime.execute(control(runtime, CycleCommand.START))
        assert rejected.value.code == "COMMAND_UNAVAILABLE"
        assert runtime.snapshot.cycle.state == MachineState.IDLE
        assert runtime.snapshot.session_id is None
    finally:
        await runtime.shutdown()
        await worker.close()


@pytest.mark.parametrize("preset", ["quick-cold", "daily", "delicates"])
def test_presets_complete_with_consistent_measured_readings_and_durable_results(client, preset):
    ready(client, program=preset, weight=5)
    accept(client, "start")
    program = PROGRAMS[preset].program
    controller = client.app.state.simulation.runtime
    frames = []
    for _ in range(600):
        snapshot = status(client)
        cycle = snapshot["cycle"]
        readings = cycle["readings"]
        frames.append(snapshot)

        assert cycle["fault"] is None
        assert sum(cycle["outputs"].values()) <= 1
        if cycle["state"] == "completed":
            assert readings["spin_speed_rpm"] == readings["water_level_percent"] == 0
            assert not readings["door_locked"]
            assert readings["water_temperature_c"] <= program.max_unlock_temperature_c
            assert snapshot["progress"]["overall_progress_percent"] == 100
            assert snapshot["progress"]["estimated_remaining_cycle_seconds"] == 0
            break

        assert readings["door_closed"] and readings["door_locked"]
        if cycle["outputs"]["heater_active"]:
            assert readings["water_level_percent"] >= program.min_agitation_water_percent
        client.portal.call(controller.tick)
    else:
        pytest.fail("Preset did not finish within 600 simulated seconds")

    observed_stages = [stage for stage, _ in groupby(frame["cycle"]["stage"] for frame in frames)]
    expected_stages = ["wash_fill"]
    if program.target_temperature_c is not None:
        expected_stages.append("wash_heat")
    expected_stages.extend(["wash_agitate", "wash_stop", "wash_drain"])
    expected_stages.extend(["rinse_fill", "rinse_agitate", "rinse_stop", "rinse_drain"] * program.rinse_count)
    expected_stages.extend(["spin", "spin_stop", "cool_down", "complete"])
    assert observed_stages == expected_stages

    def cycles(stage):
        return [frame["cycle"] for frame in frames if frame["cycle"]["stage"] == stage]

    assert frames[0]["cycle"]["readings"]["water_level_percent"] == 0
    assert all(cycle["water_target_percent"] == 50 for stage in ("wash_fill", "rinse_fill") for cycle in cycles(stage))
    assert any(cycle["readings"]["water_level_percent"] == 5 for cycle in cycles("wash_fill"))
    assert all(cycle["readings"]["water_level_percent"] == 50
               for stage in ("wash_agitate", "rinse_agitate") for cycle in cycles(stage))
    assert all(cycle["water_target_percent"] == 0 for stage in ("wash_drain", "rinse_drain") for cycle in cycles(stage))
    assert all(cycle["readings"]["water_level_percent"] == 0 for cycle in cycles("spin"))
    assert max(cycle["readings"]["water_temperature_c"] for cycle in cycles("wash_agitate")) == (
        25 if program.target_temperature_c is None else program.target_temperature_c
    )
    for stage, target in (("wash_agitate", program.wash_speed_rpm), ("rinse_agitate", program.rinse_speed_rpm),
                          ("spin", program.spin_speed_rpm)):
        assert max(cycle["readings"]["spin_speed_rpm"] for cycle in cycles(stage)) == target

    history_flush(client)
    response = client.get(PATH + "/history/" + frames[-1]["session_id"])
    assert response.status_code == 200, response.text
    session = response.json()
    assert session["status"] == "completed"
    assert session["terminal_at_utc"]
    assert session["rinses_completed"] == program.rinse_count
    assert session["identity"]["program"]["target_temperature_c"] == program.target_temperature_c


CUSTOM_FIELDS = {
    "target_temperature_c": 35,
    "wash_duration_seconds": 4,
    "wash_speed_rpm": 55,
    "rinse_count": 2,
    "spin_speed_rpm": 300,
    "spin_duration_seconds": 4,
    "manual_fill_target_percent": 28.5,
}


def configure_custom(client, **fields):
    return accept(client, "configure_custom", **{**CUSTOM_FIELDS, **fields})


@pytest.mark.parametrize(("field", "value"), [
    ("target_temperature_c", 24.9), ("target_temperature_c", 90.1), ("target_temperature_c", True),
    ("wash_duration_seconds", 0), ("wash_duration_seconds", 3601), ("wash_duration_seconds", 4.5),
    ("wash_speed_rpm", 0), ("wash_speed_rpm", 121), ("wash_speed_rpm", "55"),
    ("rinse_count", -1), ("rinse_count", 6), ("rinse_count", False),
    ("spin_speed_rpm", 0), ("spin_speed_rpm", 1201),
    ("spin_duration_seconds", 0), ("spin_duration_seconds", 3601),
    ("manual_fill_target_percent", 19.9), ("manual_fill_target_percent", 65.1),
])
def test_custom_validation_rejects_unsafe_or_invalid_settings(client, field, value):
    configure_custom(client)
    original = status(client)
    result = post(client, "configure_custom", **{**CUSTOM_FIELDS, field: value})
    assert result.status_code == 422
    assert result.json()["error"]["code"] == "VALIDATION_ERROR"
    assert any(detail["location"][-1] == field for detail in result.json()["error"]["details"])
    assert status(client)["selected_program"] == original["selected_program"]
    assert status(client)["command_revision"] == original["command_revision"]


def test_custom_bounds_and_weight_validation_do_not_bypass_start(client):
    limits = client.get(PATH + "/custom-wash/limits").json()
    assert limits["manual_fill_target_percent"] == [20, 65]
    assert limits["target_temperature_c"] == [25, 90]
    configure_custom(client, target_temperature_c=90, wash_duration_seconds=3600,
                     spin_duration_seconds=3600, wash_speed_rpm=120, spin_speed_rpm=1200,
                     rinse_count=5, manual_fill_target_percent=20)
    assert status(client)["selected_program"]["program"]["cycle_timeout_seconds"] > 7200
    for weight, reason in ((0, "LOAD_EMPTY"), (10, "LOAD_OVERLOAD")):
        accept(client, "set_load", weight_kg=weight)
        blocked = status(client)
        assert blocked["start_blocker"]["code"] == reason
        assert blocked["recommended_fill_target_percent"] is None
        assert blocked["cycle"]["readings"]["door_locked"] is False
        assert post(client, "start").status_code == 409
        assert status(client)["session_id"] is None
    assert client.get(PATH + "/history").json()["items"] == []


@pytest.mark.parametrize("manual,temperature,expected_fill", [(28.5, 35, 28.5), (None, None, 50)])
def test_custom_fill_drives_all_rinses_eta_and_completed_history(client, manual, temperature, expected_fill):
    configure_custom(client, manual_fill_target_percent=manual, target_temperature_c=temperature)
    accept(client, "set_load", weight_kg=5)
    ready_status = status(client)
    assert ready_status["recommended_fill_target_percent"] == 50
    assert ready_status["cycle"]["readings"]["door_closed"]
    assert ready_status["cycle"]["readings"]["door_locked"]

    accept(client, "start")
    initial = status(client)
    assert initial["cycle"]["water_target_percent"] == expected_fill
    estimate = initial["progress"]["estimated_remaining_cycle_seconds"]
    assert estimate is not None
    assert post(client, "configure_custom", **{**CUSTOM_FIELDS, "spin_speed_rpm": 420}).status_code == 409
    assert post(client, "set_load", weight_kg=7).status_code == 409

    runtime = client.app.state.simulation.runtime
    samples = [initial]
    for _ in range(300):
        client.portal.call(runtime.tick)
        current = status(client)
        samples.append(current)
        assert current["cycle"]["fault"] is None
        if current["cycle"]["state"] == "completed":
            break
        assert current["cycle"]["readings"]["door_locked"]
    else:
        pytest.fail("Custom wash did not complete within 300 simulated ticks")

    def frames(stage):
        return [item["cycle"] for item in samples if item["cycle"]["stage"] == stage]

    assert all(frame["water_target_percent"] == expected_fill
               for stage in ("wash_fill", "rinse_fill") for frame in frames(stage))
    assert {frame["current_rinse_number"] for frame in frames("rinse_fill")} == {1, 2}
    assert all(frame["readings"]["water_level_percent"] == expected_fill
               for frame in frames("rinse_agitate"))
    assert bool(frames("wash_heat")) == (temperature is not None)
    assert max(frame["readings"]["water_temperature_c"] for frame in frames("wash_agitate")) == (temperature or 25)
    assert max(frame["readings"]["spin_speed_rpm"] for frame in frames("spin")) == 300
    assert all(frame["readings"]["water_level_percent"] == 0 for frame in frames("spin"))
    assert current["cycle"]["elapsed_seconds"] == estimate
    assert current["cycle"]["readings"]["door_locked"] is False
    assert current["progress"]["overall_progress_percent"] == 100

    history_flush(client)
    session_id = current["session_id"]
    session = client.get(PATH + "/history/" + session_id).json()
    assert session["status"] == "completed"
    assert session["identity"]["program"]["spin_speed_rpm"] == 300
    assert session["identity"]["custom_wash"] == {
        "version": 1, "resolved_fill_target_percent": expected_fill, "manual_fill_target_percent": manual,
    }

    async def stored_payload():
        async with main.engine.connect() as conn:
            payload = await conn.scalar(text(
                "SELECT payload FROM washing_session_events WHERE session_id = :key ORDER BY revision LIMIT 1"
            ), {"key": session_id})
        return json.loads(payload)

    # The prior release can still read the unchanged program/event representation.
    payload = client.portal.call(stored_payload)
    assert "custom_wash" not in payload["identity"]
    legacy = SessionEvent.from_dict(payload)
    assert legacy.identity.program.spin_speed_rpm == 300
    assert legacy.identity.custom_wash is None
    assert legacy.identity.schema_version == 1
    repo = client.app.state.simulation.history
    recorded = client.portal.call(repo.list_events, runtime.snapshot.session_id)
    original = recorded[0].event
    assert client.portal.call(repo.record, original) == WriteResult.DUPLICATE
    different = replace(original, identity=replace(original.identity, custom_wash=CustomWashSnapshot(35, 35)))
    with pytest.raises(SessionConflict, match="cannot change"):
        client.portal.call(repo.record, different)


def test_custom_pause_resume_cancel_keeps_the_original_persisted_snapshot(app_setup):
    with TestClient(app_setup, **LOCAL) as client:
        configure_custom(client, manual_fill_target_percent=65, target_temperature_c=None)
        accept(client, "set_load", weight_kg=3)
        accept(client, "start")
        step(client, lambda s: s["cycle"]["stage"] == "wash_agitate" and s["cycle"]["readings"]["spin_speed_rpm"] > 0)
        accept(client, "pause")
        paused = step(client, lambda s: s["cycle"]["state"] == "paused")
        assert paused["cycle"]["readings"]["spin_speed_rpm"] == 0
        assert paused["cycle"]["readings"]["door_locked"]
        assert post(client, "configure_custom", **CUSTOM_FIELDS).status_code == 409
        accept(client, "resume")
        step(client, lambda s: s["cycle"]["readings"]["spin_speed_rpm"] > 0)
        accept(client, "cancel")
        cancelled = step(client, lambda s: s["cycle"]["state"] == "cancelled")
        assert cancelled["cycle"]["readings"]["water_level_percent"] == 0
        assert cancelled["cycle"]["readings"]["spin_speed_rpm"] == 0
        assert cancelled["cycle"]["readings"]["door_locked"] is False
        history_flush(client)
        session_id = cancelled["session_id"]
        accept(client, "reset")
        configure_custom(client, manual_fill_target_percent=20, spin_speed_rpm=101)

    with TestClient(app_setup, **LOCAL) as reopened:
        assert status(reopened)["cycle"]["state"] == "idle"
        session = reopened.get(PATH + "/history/" + session_id).json()
        assert session["status"] == "cancelled"
        assert session["identity"]["custom_wash"]["manual_fill_target_percent"] == 65
        assert session["identity"]["program"]["spin_speed_rpm"] == 300


@pytest.mark.asyncio
async def test_custom_start_requires_independent_lock_and_safe_water():
    sensors = VirtualSensorEngine()
    sensors.update(door_closed=True)
    worker = SessionPersistenceWorker(AcknowledgingWriter())
    runtime = SimulationRuntime(worker, sensors=sensors)
    try:
        snapshot = runtime.snapshot
        await runtime.execute(ConfigureCustom(
            action=SetupAction.CONFIGURE_CUSTOM, generation=snapshot.generation, revision=snapshot.revision,
            command_id=uuid4(), **CUSTOM_FIELDS,
        ))
        snapshot = runtime.snapshot
        await runtime.execute(SetLoad(action=SetupAction.SET_LOAD, weight_kg=5, generation=snapshot.generation,
                                      revision=snapshot.revision, command_id=uuid4()))
        with pytest.raises(AppError, match="lock is not confirmed"):
            await runtime.execute(control(runtime, CycleCommand.START))
        assert runtime.snapshot.session_id is None
    finally:
        await runtime.shutdown()
        await worker.close()

    sensors.update(door_locked=True)
    cycle = WashingCycleEngine(sensors)
    with pytest.raises(ValueError, match="safe water requirement"):
        cycle.start(WashingProgram(min_agitation_water_percent=30), fixed_fill_target_percent=20)
    assert cycle.status.state == MachineState.IDLE


@pytest.mark.parametrize(("field", "value"), [
    ("target_temperature_c", float("nan")), ("manual_fill_target_percent", float("inf")),
    ("wash_duration_seconds", True), ("spin_duration_seconds", False),
    ("spin_speed_rpm", 100.5), ("cycle_timeout_seconds", 43_200),
])
def test_custom_rejects_nonfinite_values_and_client_deadlines(client, field, value):
    draft = body(status(client), "configure_custom", **{**CUSTOM_FIELDS, field: value})
    response = client.post(PATH + "/commands", content=json.dumps(draft),
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 422, response.text
    assert any(item["location"][-1] == field for item in response.json()["error"]["details"])
    assert status(client)["selected_program"] is None


@pytest.mark.parametrize("maximum", [False, True], ids=["all-minimum", "all-maximum-heavy-load"])
def test_custom_joint_boundaries_reach_safe_completion(client, maximum):
    settings = {
        "target_temperature_c": 90 if maximum else 25,
        "wash_duration_seconds": 3600 if maximum else 1,
        "wash_speed_rpm": 120 if maximum else 1,
        "rinse_count": 5 if maximum else 0,
        "spin_speed_rpm": 1200 if maximum else 1,
        "spin_duration_seconds": 3600 if maximum else 1,
        "manual_fill_target_percent": 65 if maximum else 20,
    }
    weight = 9 if maximum else 0.01
    configure_custom(client, **settings)
    accept(client, "set_load", weight_kg=weight)
    accept(client, "start")
    running = client.app.state.simulation
    runtime = running.runtime
    initial = runtime.snapshot
    deadline = initial.selected_program.program.cycle_timeout_seconds
    estimate = initial.progress.estimated_remaining_cycle_seconds
    assert estimate is not None
    assert 0 < estimate < deadline <= MAX_CYCLE_TIMEOUT_SECONDS
    assert initial.cycle.remaining_cycle_seconds == deadline

    async def run_to_end():
        wash_ticks = spin_ticks = rinse_fills = 0
        seen_fill_numbers = set()
        peak_water = peak_temperature = peak_rpm = 0
        for _ in range(deadline):
            current = (await runtime.tick()).cycle
            assert current.fault is None
            peak_water = max(peak_water, current.readings.water_level_percent)
            peak_temperature = max(peak_temperature, current.readings.water_temperature_c)
            peak_rpm = max(peak_rpm, current.readings.spin_speed_rpm)
            assert len(current.outputs.active_operations) <= 1
            if current.state == MachineState.COMPLETED:
                break
            assert current.readings.door_locked
            assert current.remaining_cycle_seconds + current.elapsed_seconds == deadline
            if current.stage in (CycleStage.WASH_FILL, CycleStage.RINSE_FILL):
                assert current.water_target_percent == settings["manual_fill_target_percent"]
            if current.stage == CycleStage.RINSE_FILL:
                seen_fill_numbers.add(current.current_rinse_number)
                rinse_fills += 1
            if current.stage == CycleStage.WASH_AGITATE:
                assert current.readings.water_level_percent == settings["manual_fill_target_percent"]
                wash_ticks += current.readings.spin_speed_rpm == settings["wash_speed_rpm"]
            if current.stage == CycleStage.SPIN:
                assert current.readings.water_level_percent == 0
                spin_ticks += current.readings.spin_speed_rpm == settings["spin_speed_rpm"]
            if current.elapsed_seconds % 100 == 0:
                await asyncio.wait_for(running.worker.wait_idle(), timeout=5)
        else:
            pytest.fail("Joint boundary program exceeded its safety deadline")
        assert current.elapsed_seconds == estimate
        assert wash_ticks == settings["wash_duration_seconds"]
        assert spin_ticks == settings["spin_duration_seconds"]
        assert seen_fill_numbers == set(range(1, settings["rinse_count"] + 1))
        assert bool(rinse_fills) == maximum
        assert peak_water == settings["manual_fill_target_percent"]
        assert peak_rpm == settings["spin_speed_rpm"]
        assert peak_temperature == settings["target_temperature_c"]
        assert current.rinses_completed == settings["rinse_count"]
        assert current.readings.water_level_percent == current.readings.spin_speed_rpm == 0
        assert current.readings.water_temperature_c <= initial.selected_program.program.max_unlock_temperature_c
        assert not current.readings.door_locked
        await asyncio.wait_for(running.worker.wait_idle(), timeout=5)
        return runtime.snapshot.session_id

    session_id = client.portal.call(run_to_end)
    persisted = client.get(f"{PATH}/history/{session_id}").json()
    assert persisted["status"] == "completed"
    assert persisted["identity"]["load"]["weight_kg"] == weight
    assert persisted["identity"]["custom_wash"]["resolved_fill_target_percent"] == settings["manual_fill_target_percent"]


def test_backend_rejects_start_bound_to_reviewed_setup_after_program_changes(client):
    configure_custom(client)
    accept(client, "set_load", weight_kg=5)
    reviewed = status(client)
    request = body(reviewed, "start")
    configure_custom(client, spin_speed_rpm=1200)
    stale = client.post(PATH + "/commands", json=request)
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STALE_SNAPSHOT"
    assert status(client)["cycle"]["state"] == "idle"
    assert status(client)["session_id"] is None


@pytest.mark.parametrize(("event", "fault"), [
    (ResourceFaultEvent(1, VirtualResource.FLOW), "fill_timeout"),
    (ResourceFaultEvent(1, VirtualResource.HEAT), "heating_timeout"),
    (ResourceFaultEvent(1, VirtualResource.MOTION), "motor_ramp_timeout"),
    (ResourceFaultEvent(43, VirtualResource.FLOW), "drain_timeout"),
    (SensorFaultEvent(5, SensorChannel.DOOR_LOCKED, FeedbackMode.LIVE, value=False), "door_unlocked"),
    (SensorFaultEvent(2, SensorChannel.WATER_LEVEL, FeedbackMode.LIVE, value=81), "water_overflow"),
])
def test_custom_faults_latch_with_outputs_off_and_persisted(app_setup, monkeypatch, event, fault):
    def custom_runtime(worker):
        sensors = VirtualSensorEngine()
        sensors.update(door_closed=True, door_locked=True)
        cycle = WashingCycleEngine(sensors, fault_scenario=FaultScenario((event,)))
        return SimulationRuntime(worker, controller=cycle, sensors=sensors)

    monkeypatch.setattr(main, "launch_simulation", partial(launch_simulation, auto_tick=False, make_runtime=custom_runtime))
    with TestClient(app_setup, **LOCAL) as client:
        configure_custom(client, manual_fill_target_percent=20, target_temperature_c=90)
        accept(client, "set_load", weight_kg=9)
        accept(client, "start")
        faulted = step(client, lambda current: current["cycle"]["state"] == "fault", maximum=75)
        assert not any(faulted["cycle"]["outputs"].values())
        assert faulted["cycle"]["fault"]["code"] == fault
        assert faulted["safety"]["first_fault"]["code"] == fault
        assert faulted["progress"]["estimated_remaining_cycle_seconds"] is None
        assert "start" not in faulted["allowed_commands"]
        assert post(client, "configure_custom", **CUSTOM_FIELDS).status_code == 409
        history_flush(client)
        stored = client.get(f"{PATH}/history/{faulted['session_id']}").json()
        assert stored["status"] == "faulted"
        assert stored["fault"]["code"] == fault
        assert stored["identity"]["custom_wash"]["resolved_fill_target_percent"] == 20


def test_history_events_read_first_custom_write_consistently(client):
    configure_custom(client)
    accept(client, "set_load", weight_kg=5)
    accept(client, "start")
    history_flush(client)
    runtime = client.app.state.simulation.runtime
    repository = client.app.state.simulation.history
    session_id = runtime.snapshot.session_id
    key = str(session_id)
    path = main.engine.url.database
    tables = ("washing_sessions", "washing_session_events", "washing_session_custom_wash")

    # Hold one already validated write and commit it just as the event query begins.
    with closing(sqlite3.connect(path)) as db, db:
        saved = {table: db.execute(f"SELECT * FROM {table} WHERE session_id = ?", (key,)).fetchall()
                 for table in tables}
        for table in reversed(tables):
            db.execute(f"DELETE FROM {table} WHERE session_id = ?", (key,))

    committed = False

    def commit_on_event_query(_connection, _cursor, statement, _parameters, _context, _executemany):
        nonlocal committed
        if committed or "FROM washing_session_events" not in statement:
            return
        committed = True
        with closing(sqlite3.connect(path)) as writer, writer:
            writer.execute("PRAGMA foreign_keys = ON")
            for table in tables:
                for row in saved[table]:
                    placeholders = ", ".join("?" for _ in row)
                    writer.execute(f"INSERT INTO {table} VALUES ({placeholders})", row)

    event.listen(main.engine.sync_engine, "before_cursor_execute", commit_on_event_query)
    try:
        records = client.portal.call(repository.list_events, session_id)
    finally:
        event.remove(main.engine.sync_engine, "before_cursor_execute", commit_on_event_query)
    assert committed
    assert len(records) == 1
    assert records[0].event.identity.custom_wash == CustomWashSnapshot(28.5, 28.5)

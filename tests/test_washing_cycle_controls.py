from dataclasses import FrozenInstanceError, replace

import pytest

from backend.app.machine.heating import HEATING_TIMEOUT_SECONDS, HeatingFault
from backend.app.machine.motor import (
    MOTOR_RAMP_TIMEOUT_SECONDS,
    MOTOR_STOP_TIMEOUT_SECONDS,
    MotorFault,
)
from backend.app.machine.sensors import VirtualSensorEngine
from backend.app.machine.states import MachineState
from backend.app.machine.wash_program import WashingProgram
from backend.app.machine.washing_cycle import (
    CANCEL_SHUTDOWN_TIMEOUT_SECONDS,
    ControlPhase,
    CycleCommand,
    CycleFaultCode,
    CycleOutputs,
    CycleStage,
    FaultSource,
    WashingCycleEngine,
)
from backend.app.machine.water_management import DRAIN_TIMEOUT, FILL_TIMEOUT, WaterFault


PROGRAM = WashingProgram(
    target_temperature_c=52,
    wash_duration_seconds=3,
    rinse_count=2,
    rinse_duration_seconds=2,
    spin_duration_seconds=3,
    spin_speed_rpm=350,
    max_unlock_temperature_c=38,
    cycle_timeout_seconds=300,
)
TERMINAL = (MachineState.COMPLETED, MachineState.CANCELLED, MachineState.FAULT)
ACTIVE_STAGES = tuple(stage for stage in CycleStage if stage not in (
    CycleStage.IDLE, CycleStage.COMPLETE,
))
MOTOR_RUN_STAGES = (CycleStage.WASH_AGITATE, CycleStage.RINSE_AGITATE, CycleStage.SPIN)


def make_cycle(program=PROGRAM, *, start=True, **readings):
    sensors = VirtualSensorEngine()
    sensors.update(weight_kg=5, door_closed=True, door_locked=True)
    sensors.update(**readings)
    engine = WashingCycleEngine(sensors)
    if start:
        engine.start(program)
    return sensors, engine


def drive_until(engine, condition, limit=300, **inputs):
    for elapsed in range(limit + 1):
        status = engine.status
        if condition(status):
            return status
        if status.state in TERMINAL:
            pytest.fail(f"Unexpected terminal status: {status}")
        if elapsed < limit:
            engine.tick(**inputs)
    pytest.fail("Simulated state did not arrive within the test budget")


def go_to(engine, stage):
    return drive_until(engine, lambda status: status.stage == stage)


def settle_pause(engine):
    return drive_until(engine, lambda status: status.state == MachineState.PAUSED, limit=20)


def assert_time_accounting(status):
    assert status.simulated_elapsed_seconds == (
        status.elapsed_seconds + status.paused_seconds + status.shutdown_seconds
    )


def assert_safe_outputs(status):
    outputs = status.outputs
    assert sum((outputs.inlet_valve_active, outputs.drain_pump_active,
                outputs.heater_active, outputs.motor_drive_enabled)) <= 1
    if outputs.motor_drive_enabled:
        assert status.readings.door_closed and status.readings.door_locked
    if outputs.drain_pump_active or outputs.inlet_valve_active or outputs.heater_active:
        assert status.readings.spin_speed_rpm == 0


def assert_faulted(status, source, code, stage):
    assert status.state == MachineState.FAULT
    assert status.outputs == CycleOutputs()
    assert status.control_phase == ControlPhase.NONE
    assert status.fault is not None
    assert status.fault.source is source
    assert status.fault.code is code
    assert status.fault.stage is stage
    assert status.fault.elapsed_seconds == status.elapsed_seconds
    assert status.fault.simulated_elapsed_seconds == status.simulated_elapsed_seconds
    assert status.allowed_commands == (CycleCommand.RESET,)


def assert_commands(engine, *allowed):
    status = engine.status
    assert status.allowed_commands == allowed
    for command in CycleCommand:
        if command in allowed:
            continue
        invoke = getattr(engine, command.value)
        with pytest.raises(RuntimeError):
            if command == CycleCommand.START:
                invoke(PROGRAM)
            else:
                invoke()
        assert engine.status == status


def test_command_matrix_rejects_duplicates_and_invalid_commands_atomically():
    _, engine = make_cycle(start=False)
    assert_commands(engine, CycleCommand.START)
    engine.start(PROGRAM)
    assert_commands(engine, CycleCommand.PAUSE, CycleCommand.CANCEL)
    engine.pause()
    assert_commands(engine, CycleCommand.CANCEL)
    engine.tick()
    assert_commands(engine, CycleCommand.RESUME, CycleCommand.CANCEL)
    assert engine.resume().state == MachineState.PREPARING
    assert_commands(engine, CycleCommand.PAUSE, CycleCommand.CANCEL)

    go_to(engine, CycleStage.WASH_AGITATE)
    assert_commands(engine, CycleCommand.PAUSE, CycleCommand.CANCEL)
    engine.cancel()
    assert_commands(engine)
    for phase in (ControlPhase.CANCELLING_DRAIN, ControlPhase.CANCELLING_COOL):
        drive_until(engine, lambda status: status.control_phase == phase)
        assert_commands(engine)
    terminal = drive_until(engine, lambda status: status.state == MachineState.CANCELLED)
    assert_commands(engine, CycleCommand.RESET)
    assert engine.tick() == terminal
    assert engine.reset().allowed_commands == (CycleCommand.START,)


@pytest.mark.parametrize(
    "readings,match",
    [
        ({"weight_kg": 0}, "load"),
        ({"weight_kg": 10}, "load"),
        ({"door_closed": False}, "lock confirmation"),
        ({"door_locked": False}, "lock confirmation"),
    ],
)
def test_invalid_start_is_atomic(readings, match):
    _, engine = make_cycle(start=False, **readings)
    untouched = engine.status
    with pytest.raises(ValueError, match=match):
        engine.start(PROGRAM)
    assert engine.status == untouched
    with pytest.raises(TypeError, match="WashingProgram"):
        engine.start({})
    assert engine.status == untouched


@pytest.mark.parametrize("stage", ACTIVE_STAGES)
def test_pause_and_resume_preserve_stage_and_complete_the_cycle(stage):
    _, engine = make_cycle()
    before = go_to(engine, stage)
    if stage in MOTOR_RUN_STAGES:
        before = engine.tick()
        assert before.readings.spin_speed_rpm > 0
    requested = engine.pause()
    assert requested.control_phase == ControlPhase.PAUSING
    assert requested.state == before.state
    assert requested.allowed_commands == (CycleCommand.CANCEL,)
    assert not requested.outputs.inlet_valve_active
    assert not requested.outputs.drain_pump_active
    assert not requested.outputs.heater_active
    assert requested.readings.door_locked

    last_speed = requested.readings.spin_speed_rpm
    for _ in range(20):
        status = engine.tick()
        assert 0 <= last_speed - status.readings.spin_speed_rpm <= 150
        assert status.stage == stage
        assert status.stage_elapsed_seconds == before.stage_elapsed_seconds
        assert status.elapsed_seconds == before.elapsed_seconds
        assert status.rinses_completed == before.rinses_completed
        assert status.readings.door_locked
        assert_time_accounting(status)
        assert_safe_outputs(status)
        last_speed = status.readings.spin_speed_rpm
        if status.state == MachineState.PAUSED:
            break

    assert status.state == MachineState.PAUSED
    assert status.outputs == CycleOutputs()
    assert status.readings.spin_speed_rpm == 0
    for paused_seconds in range(1, 4):
        frozen = engine.tick()
        assert frozen.state == MachineState.PAUSED
        assert frozen.readings == status.readings
        assert frozen.elapsed_seconds == before.elapsed_seconds
        assert frozen.remaining_cycle_seconds == before.remaining_cycle_seconds
        assert frozen.paused_seconds == paused_seconds
        assert frozen.shutdown_seconds == status.shutdown_seconds
        assert_time_accounting(frozen)

    resumed = engine.resume()
    assert resumed.state == before.state
    assert resumed.stage == before.stage
    assert resumed.rinses_completed == before.rinses_completed
    assert resumed.remaining_cycle_seconds == before.remaining_cycle_seconds
    assert resumed.stage_elapsed_seconds == before.stage_elapsed_seconds
    assert resumed.control_phase == ControlPhase.NONE
    completed = drive_until(engine, lambda item: item.state == MachineState.COMPLETED)
    assert completed.rinses_completed == PROGRAM.rinse_count
    assert completed.outputs == CycleOutputs()
    assert not completed.readings.door_locked
    assert completed.readings.spin_speed_rpm == 0
    assert_time_accounting(completed)


@pytest.mark.parametrize(
    "stage,flag,deadline,source,code",
    [
        (CycleStage.WASH_FILL, "flow_available", FILL_TIMEOUT, FaultSource.WATER, WaterFault.FILL_TIMEOUT),
        (CycleStage.WASH_HEAT, "heat_available", HEATING_TIMEOUT_SECONDS, FaultSource.HEATER, HeatingFault.TIMEOUT),
        (CycleStage.WASH_DRAIN, "flow_available", DRAIN_TIMEOUT, FaultSource.WATER, WaterFault.DRAIN_TIMEOUT),
        (CycleStage.RINSE_FILL, "flow_available", FILL_TIMEOUT, FaultSource.WATER, WaterFault.FILL_TIMEOUT),
        (CycleStage.WASH_AGITATE, "speed_change_available", MOTOR_RAMP_TIMEOUT_SECONDS, FaultSource.MOTOR, MotorFault.RAMP_TIMEOUT),
    ],
)
def test_pause_preserves_child_operation_timeout(stage, flag, deadline, source, code):
    _, engine = make_cycle()
    entered = go_to(engine, stage)
    for _ in range(deadline - 2):
        before = engine.tick(**{flag: False})
        assert before.stage == stage

    engine.pause()
    paused = settle_pause(engine)
    for _ in range(3):
        assert engine.tick().readings == paused.readings

    assert engine.resume().stage_elapsed_seconds == deadline - 2
    assert engine.tick(**{flag: False}).stage_elapsed_seconds == deadline - 1
    faulted = engine.tick(**{flag: False})
    assert_faulted(faulted, source, code, stage)
    assert faulted.elapsed_seconds == entered.elapsed_seconds + deadline
    assert faulted.paused_seconds == 3
    assert faulted.shutdown_seconds == 1
    assert_time_accounting(faulted)


def test_pause_does_not_reset_an_existing_braking_timeout():
    _, engine = make_cycle()
    go_to(engine, CycleStage.SPIN_STOP)
    for _ in range(MOTOR_STOP_TIMEOUT_SECONDS - 2):
        before = engine.tick(speed_change_available=False)
        assert before.stage == CycleStage.SPIN_STOP
    engine.pause()
    waiting = engine.tick(speed_change_available=False)
    assert waiting.control_phase == ControlPhase.PAUSING
    assert waiting.state == MachineState.RUNNING
    failed = engine.tick(speed_change_available=False)
    assert_faulted(failed, FaultSource.MOTOR, MotorFault.STOP_TIMEOUT, CycleStage.SPIN_STOP)
    assert failed.fault.control_phase == ControlPhase.PAUSING
    assert failed.elapsed_seconds == before.elapsed_seconds
    assert failed.shutdown_seconds == 2
    assert failed.readings.door_locked


def test_pause_and_resume_preserve_dwell_without_counting_the_resumed_ramp():
    _, engine = make_cycle()
    go_to(engine, CycleStage.WASH_AGITATE)
    assert engine.tick().readings.spin_speed_rpm == PROGRAM.wash_speed_rpm
    assert engine.tick().stage == CycleStage.WASH_AGITATE  # one second at target
    engine.pause()
    settle_pause(engine)
    engine.resume()
    assert engine.tick().stage == CycleStage.WASH_AGITATE  # reacquire target
    assert engine.tick().stage == CycleStage.WASH_AGITATE  # second at target
    assert engine.tick().stage == CycleStage.WASH_STOP     # third at target


def test_repeated_interruption_preserves_rinse_index_and_cycle_budget():
    _, engine = make_cycle()
    before = drive_until(
        engine,
        lambda item: item.stage == CycleStage.RINSE_FILL and item.rinses_completed == 1,
    )
    for _ in range(3):
        engine.pause()
        paused = settle_pause(engine)
        assert paused.rinses_completed == 1
        assert paused.remaining_cycle_seconds == before.remaining_cycle_seconds
        engine.tick()
        resumed = engine.resume()
        assert resumed.stage == CycleStage.RINSE_FILL
        assert resumed.stage_elapsed_seconds == 0
    done = drive_until(engine, lambda item: item.state == MachineState.COMPLETED)
    assert done.rinses_completed == 2
    assert done.paused_seconds == done.shutdown_seconds == 3


@pytest.mark.parametrize("settled", [False, True])
def test_lock_loss_faults_while_pausing_and_paused(settled):
    sensors, engine = make_cycle()
    go_to(engine, CycleStage.SPIN)
    engine.tick()
    engine.pause()
    if settled:
        settle_pause(engine)
    before = sensors.update(door_locked=False)
    assert engine.status.outputs == CycleOutputs()

    faulted = engine.tick()
    assert_faulted(faulted, FaultSource.CYCLE, CycleFaultCode.DOOR_UNLOCKED, CycleStage.SPIN)
    assert faulted.readings == before
    if settled:
        assert faulted.paused_seconds == 1
    else:
        assert faulted.fault.control_phase == ControlPhase.PAUSING
    assert_commands(engine, CycleCommand.RESET)


@pytest.mark.parametrize(
    "stage,readings,source,code",
    [
        (CycleStage.WASH_FILL, {"door_closed": False}, FaultSource.CYCLE, CycleFaultCode.DOOR_OPEN),
        (CycleStage.WASH_FILL, {"door_locked": False}, FaultSource.CYCLE, CycleFaultCode.DOOR_UNLOCKED),
        (CycleStage.WASH_FILL, {"leakage_detected": True}, FaultSource.CYCLE, CycleFaultCode.LEAKAGE),
        (CycleStage.WASH_FILL, {"water_level_percent": 81}, FaultSource.CYCLE, CycleFaultCode.OVERFLOW),
        (CycleStage.WASH_FILL, {"water_temperature_c": 95}, FaultSource.CYCLE, CycleFaultCode.OVERHEAT),
        (CycleStage.WASH_FILL, {"weight_kg": 10}, FaultSource.CYCLE, CycleFaultCode.INVALID_LOAD),
        (CycleStage.WASH_HEAT, {"water_level_percent": 19}, FaultSource.HEATER, HeatingFault.INSUFFICIENT_WATER),
        (CycleStage.SPIN, {"water_level_percent": 1}, FaultSource.CYCLE, CycleFaultCode.SPIN_WATER_HIGH),
        (CycleStage.SPIN, {"spin_speed_rpm": 75}, FaultSource.MOTOR, MotorFault.UNEXPECTED_MOTION),
    ],
)
def test_resume_revalidates_the_latest_feedback(stage, readings, source, code):
    sensors, engine = make_cycle()
    go_to(engine, stage)
    engine.pause()
    held = settle_pause(engine)
    sensors.update(**readings)
    faulted = engine.resume()
    assert_faulted(faulted, source, code, stage)
    assert faulted.elapsed_seconds == held.elapsed_seconds
    assert faulted.simulated_elapsed_seconds == held.simulated_elapsed_seconds


@pytest.mark.parametrize("stage", ACTIVE_STAGES)
def test_cancel_from_each_active_stage_stops_drains_cools_and_releases(stage):
    _, engine = make_cycle()
    active = go_to(engine, stage)
    if stage in MOTOR_RUN_STAGES:
        active = engine.tick()
    requested = engine.cancel()
    assert requested.control_phase == ControlPhase.CANCELLING_STOP
    assert not requested.outputs.inlet_valve_active and not requested.outputs.heater_active
    history = []
    for _ in range(CANCEL_SHUTDOWN_TIMEOUT_SECONDS):
        status = engine.tick()
        history.append(status)
        assert_safe_outputs(status)
        assert_time_accounting(status)
        assert status.elapsed_seconds == active.elapsed_seconds
        assert status.rinses_completed == active.rinses_completed
        assert status.stage == stage
        if status.state in TERMINAL:
            break
        assert status.readings.door_locked
        assert not status.outputs.inlet_valve_active
        assert not status.outputs.heater_active

    assert status.state == MachineState.CANCELLED
    assert status.fault is None
    assert not status.readings.door_locked
    assert status.readings.spin_speed_rpm == 0
    assert status.readings.water_level_percent == 0
    assert status.readings.water_temperature_c <= PROGRAM.max_unlock_temperature_c
    assert not status.readings.leakage_detected
    assert status.outputs == CycleOutputs()
    assert ControlPhase.CANCELLING_DRAIN in {item.control_phase for item in history}
    assert ControlPhase.CANCELLING_COOL in {item.control_phase for item in history}


@pytest.mark.parametrize("settled", [False, True])
def test_cancel_can_preempt_pausing_or_start_from_settled_pause(settled):
    _, engine = make_cycle()
    go_to(engine, CycleStage.SPIN)
    for _ in range(4):
        engine.tick()
    engine.pause()
    if settled:
        settle_pause(engine)
        engine.tick()
    else:
        assert engine.tick().readings.spin_speed_rpm == 200

    before = engine.status
    requested = engine.cancel()
    assert requested.control_phase == ControlPhase.CANCELLING_STOP
    assert requested.readings.spin_speed_rpm == before.readings.spin_speed_rpm
    assert requested.shutdown_seconds == before.shutdown_seconds
    done = drive_until(engine, lambda item: item.state == MachineState.CANCELLED)
    assert done.paused_seconds == before.paused_seconds
    assert done.elapsed_seconds == before.elapsed_seconds
    assert not done.readings.door_locked


def test_cancel_uses_one_braking_step_per_tick_before_draining():
    _, engine = make_cycle()
    go_to(engine, CycleStage.SPIN)
    for _ in range(4):
        engine.tick()
    assert engine.cancel().readings.spin_speed_rpm == 350
    for speed in (200, 50):
        stopping = engine.tick()
        assert stopping.readings.spin_speed_rpm == speed
        assert stopping.control_phase == ControlPhase.CANCELLING_STOP
        assert not stopping.outputs.drain_pump_active
    stationary = engine.tick()
    assert stationary.readings.spin_speed_rpm == 0
    assert stationary.control_phase == ControlPhase.CANCELLING_DRAIN


@pytest.mark.parametrize(
    "readings,code",
    [
        ({"water_level_percent": 81}, CycleFaultCode.OVERFLOW),
        ({"water_temperature_c": 95}, CycleFaultCode.OVERHEAT),
        ({"leakage_detected": True}, CycleFaultCode.LEAKAGE),
        ({"door_locked": False}, CycleFaultCode.DOOR_UNLOCKED),
    ],
)
@pytest.mark.parametrize("during_shutdown", [False, True])
def test_cancel_fault_precedence_with_unsafe_readings(readings, code, during_shutdown):
    sensors, engine = make_cycle(water_level_percent=20)
    if during_shutdown:
        engine.cancel()
        assert engine.tick().control_phase == ControlPhase.CANCELLING_DRAIN
    before = sensors.update(**readings)
    failed = engine.tick() if during_shutdown else engine.cancel()
    assert_faulted(failed, FaultSource.CYCLE, code, CycleStage.WASH_FILL)
    assert failed.readings == before
    assert failed.state != MachineState.CANCELLED


def test_cancel_child_braking_timeout_stays_faulted():
    _, engine = make_cycle()
    go_to(engine, CycleStage.SPIN)
    engine.tick()
    engine.cancel()
    for _ in range(MOTOR_STOP_TIMEOUT_SECONDS - 1):
        assert engine.tick(speed_change_available=False).control_phase == ControlPhase.CANCELLING_STOP
    failed = engine.tick(speed_change_available=False)
    assert_faulted(failed, FaultSource.MOTOR, MotorFault.STOP_TIMEOUT, CycleStage.SPIN)
    assert failed.fault.control_phase == ControlPhase.CANCELLING_STOP
    assert failed.readings.door_locked
    assert engine.tick().readings.spin_speed_rpm == 50
    assert engine.status.fault == failed.fault


def test_cancel_during_active_drain_preserves_the_remaining_child_budget():
    _, engine = make_cycle()
    go_to(engine, CycleStage.WASH_DRAIN)
    for _ in range(DRAIN_TIMEOUT - 2):
        assert engine.tick(flow_available=False).fault is None
    engine.cancel()
    assert engine.tick(flow_available=False).control_phase == ControlPhase.CANCELLING_DRAIN
    assert engine.tick(flow_available=False).fault is None
    failed = engine.tick(flow_available=False)
    assert_faulted(failed, FaultSource.WATER, WaterFault.DRAIN_TIMEOUT, CycleStage.WASH_DRAIN)
    assert failed.fault.control_phase == ControlPhase.CANCELLING_DRAIN
    assert failed.readings.door_locked


@pytest.mark.parametrize("temperature,success", [(78, True), (94, False)])
def test_cancel_shutdown_deadline_allows_safe_completion_only(temperature, success):
    sensors, engine = make_cycle()
    go_to(engine, CycleStage.SPIN)
    for _ in range(4):
        engine.tick()
    sensors.update(water_temperature_c=temperature)
    engine.cancel()

    for _ in range(MOTOR_STOP_TIMEOUT_SECONDS - 3):
        assert engine.tick(speed_change_available=False).control_phase == ControlPhase.CANCELLING_STOP
    for _ in range(3):
        draining = engine.tick()
    assert draining.control_phase == ControlPhase.CANCELLING_DRAIN

    sensors.update(water_level_percent=10)
    for _ in range(DRAIN_TIMEOUT - 1):
        assert engine.tick(flow_available=False).control_phase == ControlPhase.CANCELLING_DRAIN
    assert engine.tick().control_phase == ControlPhase.CANCELLING_COOL

    for _ in range(CANCEL_SHUTDOWN_TIMEOUT_SECONDS - MOTOR_STOP_TIMEOUT_SECONDS - DRAIN_TIMEOUT - 1):
        cooling = engine.tick()
        assert cooling.control_phase == ControlPhase.CANCELLING_COOL
        assert cooling.readings.door_locked
    final = engine.tick()
    assert final.shutdown_seconds == CANCEL_SHUTDOWN_TIMEOUT_SECONDS
    if success:
        assert final.state == MachineState.CANCELLED
        assert not final.readings.door_locked
        assert final.readings.water_temperature_c == PROGRAM.max_unlock_temperature_c
    else:
        assert_faulted(final, FaultSource.CYCLE, CycleFaultCode.CANCEL_TIMEOUT, CycleStage.SPIN)
        assert final.fault.control_phase == ControlPhase.CANCELLING_COOL
        assert final.readings.door_locked
        with pytest.raises(RuntimeError, match="Reset requires"):
            engine.reset()


def test_fault_rejects_controls_and_keeps_first_fault_through_coasting():
    sensors, engine = make_cycle()
    go_to(engine, CycleStage.SPIN)
    engine.tick()
    engine.pause()
    sensors.update(door_locked=False)
    failed = engine.tick()
    assert_faulted(failed, FaultSource.CYCLE, CycleFaultCode.DOOR_UNLOCKED, CycleStage.SPIN)
    assert_commands(engine, CycleCommand.RESET)
    sensors.update(leakage_detected=True)
    for _ in range(3):
        coast = engine.tick()
        assert coast.fault == failed.fault
        assert coast.simulated_elapsed_seconds == failed.simulated_elapsed_seconds
        assert coast.outputs == CycleOutputs()
    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()


def test_pause_does_not_affect_a_second_controller_or_mutate_old_snapshots():
    _, first = make_cycle()
    _, second = make_cycle()
    before = first.pause()
    assert second.tick().elapsed_seconds == 1
    assert second.status.outputs.inlet_valve_active
    assert first.tick().state == MachineState.PAUSED
    assert before.state == MachineState.PREPARING
    assert before.control_phase == ControlPhase.PAUSING
    with pytest.raises(FrozenInstanceError):
        before.paused_seconds = 10
    assert first.status.elapsed_seconds == 0


def test_invalid_tick_inputs_do_not_advance_interruption_clocks():
    _, engine = make_cycle()
    phase = engine.cancel()
    with pytest.raises(ValueError, match="flow_available"):
        engine.tick(flow_available=1)
    assert engine.status == phase


def test_pause_does_not_consume_the_overall_cycle_timeout():
    program = replace(PROGRAM, cycle_timeout_seconds=2)
    _, engine = make_cycle(program, water_level_percent=45)
    assert engine.tick().stage == CycleStage.WASH_HEAT
    engine.pause()
    paused = settle_pause(engine)
    assert paused.remaining_cycle_seconds == 1
    for _ in range(5):
        held = engine.tick()
        assert held.remaining_cycle_seconds == 1
    engine.resume()
    expired = engine.tick()
    assert_faulted(expired, FaultSource.CYCLE, CycleFaultCode.TIMEOUT, CycleStage.WASH_HEAT)
    assert expired.elapsed_seconds == 2
    assert expired.simulated_elapsed_seconds == 8


def test_uncommanded_motion_inhibits_cancellation_drain():
    sensors, engine = make_cycle(water_level_percent=25)
    engine.cancel()
    draining = engine.tick()
    assert draining.control_phase == ControlPhase.CANCELLING_DRAIN
    assert draining.outputs.drain_pump_active
    before = sensors.update(spin_speed_rpm=80)
    assert engine.status.outputs == CycleOutputs()

    failed = engine.tick()
    assert_faulted(failed, FaultSource.MOTOR, MotorFault.UNEXPECTED_MOTION, CycleStage.WASH_FILL)
    assert failed.fault.control_phase == ControlPhase.CANCELLING_DRAIN
    assert failed.readings == before
    assert failed.readings.door_locked


@pytest.mark.parametrize(
    "stage,reading,value,expected_output,next_stage",
    [
        (
            CycleStage.WASH_FILL, "water_level_percent", 49,
            CycleOutputs(inlet_valve_active=True), CycleStage.WASH_HEAT,
        ),
        (
            CycleStage.WASH_HEAT, "water_temperature_c", 51,
            CycleOutputs(heater_active=True), CycleStage.WASH_AGITATE,
        ),
    ],
)
def test_resume_rearms_a_target_that_became_unsatisfied(
    stage, reading, value, expected_output, next_stage,
):
    sensors, engine = make_cycle(water_level_percent=50, water_temperature_c=52)
    entered = go_to(engine, stage)
    assert entered.outputs == CycleOutputs()
    engine.pause()
    paused = settle_pause(engine)
    before = sensors.update(**{reading: value})

    resumed = engine.resume()
    assert resumed.outputs == expected_output
    assert resumed.stage == stage
    assert resumed.readings == before
    assert resumed.elapsed_seconds == paused.elapsed_seconds
    assert resumed.simulated_elapsed_seconds == paused.simulated_elapsed_seconds
    progressed = engine.tick()
    assert progressed.stage == next_stage
    assert progressed.elapsed_seconds == resumed.elapsed_seconds + 1


@pytest.mark.parametrize(
    "stage,reading,value,next_stage",
    [
        (CycleStage.WASH_FILL, "water_level_percent", 50, CycleStage.WASH_HEAT),
        (CycleStage.WASH_HEAT, "water_temperature_c", 52, CycleStage.WASH_AGITATE),
    ],
)
def test_resume_advances_once_when_a_target_was_satisfied_while_paused(
    stage, reading, value, next_stage,
):
    sensors, engine = make_cycle()
    entered = go_to(engine, stage)
    assert entered.outputs != CycleOutputs()
    engine.pause()
    settle_pause(engine)
    updated = sensors.update(**{reading: value})

    resumed = engine.resume()
    assert resumed.outputs == CycleOutputs()
    assert resumed.readings == updated
    progressed = engine.tick()
    assert progressed.stage == next_stage
    assert progressed.stage_elapsed_seconds == 0
    assert progressed.elapsed_seconds == resumed.elapsed_seconds + 1
    assert progressed.readings == updated


def start_cancel_using_full_brake_budget(engine):
    go_to(engine, CycleStage.SPIN)
    for _ in range(4):
        engine.tick()
    assert engine.cancel().readings.spin_speed_rpm == 350
    for _ in range(MOTOR_STOP_TIMEOUT_SECONDS - 3):
        status = engine.tick(speed_change_available=False)
        assert status.control_phase == ControlPhase.CANCELLING_STOP
    for expected_speed in (200, 50, 0):
        status = engine.tick()
        assert status.readings.spin_speed_rpm == expected_speed
    assert status.control_phase == ControlPhase.CANCELLING_DRAIN
    assert status.shutdown_seconds == MOTOR_STOP_TIMEOUT_SECONDS


def test_cancel_deadline_preserves_cooling_phase_when_water_returns():
    sensors, engine = make_cycle()
    start_cancel_using_full_brake_budget(engine)
    sensors.update(water_level_percent=10, water_temperature_c=94)
    for _ in range(DRAIN_TIMEOUT - 1):
        assert engine.tick(flow_available=False).control_phase == ControlPhase.CANCELLING_DRAIN
    assert engine.tick().control_phase == ControlPhase.CANCELLING_COOL

    for _ in range(CANCEL_SHUTDOWN_TIMEOUT_SECONDS - MOTOR_STOP_TIMEOUT_SECONDS - DRAIN_TIMEOUT - 1):
        assert engine.tick().control_phase == ControlPhase.CANCELLING_COOL
    before = sensors.update(water_level_percent=5)
    failed = engine.tick()
    assert_faulted(failed, FaultSource.CYCLE, CycleFaultCode.CANCEL_TIMEOUT, CycleStage.SPIN)
    assert failed.fault.control_phase == ControlPhase.CANCELLING_COOL
    assert failed.shutdown_seconds == CANCEL_SHUTDOWN_TIMEOUT_SECONDS
    assert failed.readings == before
    assert failed.readings.door_locked


@pytest.mark.parametrize("flow_returns", [False, True])
def test_cancel_deadline_retains_drain_phase_and_prefers_a_child_fault(flow_returns):
    sensors, engine = make_cycle()
    start_cancel_using_full_brake_budget(engine)
    sensors.update(water_temperature_c=94)
    status = engine.tick()
    assert status.control_phase == ControlPhase.CANCELLING_COOL

    before_redrain = CANCEL_SHUTDOWN_TIMEOUT_SECONDS - DRAIN_TIMEOUT - 1
    for _ in range(before_redrain - status.shutdown_seconds):
        assert engine.tick().control_phase == ControlPhase.CANCELLING_COOL
    sensors.update(water_level_percent=10)
    assert engine.tick().control_phase == ControlPhase.CANCELLING_DRAIN
    for _ in range(DRAIN_TIMEOUT - 1):
        assert engine.tick(flow_available=False).control_phase == ControlPhase.CANCELLING_DRAIN

    failed = engine.tick(flow_available=flow_returns)
    if flow_returns:
        assert_faulted(failed, FaultSource.CYCLE, CycleFaultCode.CANCEL_TIMEOUT, CycleStage.SPIN)
        assert failed.readings.water_level_percent == 0
    else:
        assert_faulted(failed, FaultSource.WATER, WaterFault.DRAIN_TIMEOUT, CycleStage.SPIN)
        assert failed.readings.water_level_percent == 10
    assert failed.fault.control_phase == ControlPhase.CANCELLING_DRAIN
    assert failed.shutdown_seconds == CANCEL_SHUTDOWN_TIMEOUT_SECONDS
    assert failed.readings.door_locked


@pytest.mark.parametrize(
    "stop_stage,next_stage",
    [
        (CycleStage.WASH_STOP, CycleStage.WASH_DRAIN),
        (CycleStage.RINSE_STOP, CycleStage.RINSE_DRAIN),
        (CycleStage.SPIN_STOP, CycleStage.COOL_DOWN),
    ],
)
def test_resuming_an_already_settled_stop_does_not_restart_the_drum(stop_stage, next_stage):
    _, engine = make_cycle()
    entered = go_to(engine, stop_stage)
    assert entered.readings.spin_speed_rpm > 0
    engine.pause()
    paused = settle_pause(engine)
    assert paused.readings.spin_speed_rpm == 0

    resumed = engine.resume()
    assert resumed.outputs == CycleOutputs()
    assert resumed.stage == stop_stage
    assert resumed.elapsed_seconds == entered.elapsed_seconds
    advanced = engine.tick()
    assert advanced.stage == next_stage
    assert advanced.readings.spin_speed_rpm == 0
    assert not advanced.outputs.motor_drive_enabled
    assert advanced.rinses_completed == entered.rinses_completed


def test_repeated_pause_does_not_extend_a_stalled_motor_ramp_budget():
    _, engine = make_cycle()
    entered = go_to(engine, CycleStage.SPIN)
    for tick in range(1, MOTOR_RAMP_TIMEOUT_SECONDS):
        stalled = engine.tick(speed_change_available=False)
        assert stalled.stage_elapsed_seconds == tick
        assert stalled.fault is None
        engine.pause()
        settle_pause(engine)
        engine.tick()
        resumed = engine.resume()
        assert resumed.elapsed_seconds == stalled.elapsed_seconds

    failed = engine.tick(speed_change_available=False)
    assert_faulted(failed, FaultSource.MOTOR, MotorFault.RAMP_TIMEOUT, CycleStage.SPIN)
    assert failed.elapsed_seconds == entered.elapsed_seconds + MOTOR_RAMP_TIMEOUT_SECONDS
    assert failed.paused_seconds == failed.shutdown_seconds == MOTOR_RAMP_TIMEOUT_SECONDS - 1
    assert_time_accounting(failed)

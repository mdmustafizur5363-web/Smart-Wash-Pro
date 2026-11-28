from dataclasses import FrozenInstanceError, replace

import pytest

from backend.app.machine.heating import HEATING_TIMEOUT_SECONDS, HeatingFault
from backend.app.machine.motor import MOTOR_RAMP_TIMEOUT_SECONDS, MOTOR_STOP_TIMEOUT_SECONDS, MotorFault
from backend.app.machine.sensors import VirtualSensorEngine
from backend.app.machine.states import MachineState
from backend.app.machine.wash_program import WashingProgram
from backend.app.machine.washing_cycle import (
    CycleFaultCode,
    CycleOutputs,
    CycleStage,
    FaultSource,
    WashingCycleEngine,
)
from backend.app.machine.water_management import DRAIN_TIMEOUT, FILL_TIMEOUT, WaterFault


SHORT_PROGRAM = WashingProgram(
    target_temperature_c=52,
    wash_duration_seconds=3,
    wash_speed_rpm=60,
    rinse_count=2,
    rinse_duration_seconds=2,
    rinse_speed_rpm=45,
    spin_duration_seconds=3,
    spin_speed_rpm=350,
    max_unlock_temperature_c=38,
    cycle_timeout_seconds=300,
)
TERMINAL = (MachineState.COMPLETED, MachineState.FAULT)


def make_cycle(**readings):
    sensors = VirtualSensorEngine()
    sensors.update(weight_kg=5, door_closed=True, door_locked=True)
    sensors.update(**readings)
    return sensors, WashingCycleEngine(sensors)


def run_cycle(engine, program=SHORT_PROGRAM):
    history = [engine.start(program)]
    for _ in range(program.cycle_timeout_seconds):
        if history[-1].state in TERMINAL:
            return history
        history.append(engine.tick())
    assert history[-1].state in TERMINAL, "Cycle did not reach a terminal state"
    return history


def advance_to(engine, stage):
    for _ in range(300):
        status = engine.status
        if status.stage == stage:
            assert status.state in (MachineState.PREPARING, MachineState.RUNNING)
            return status
        assert status.state not in TERMINAL, status
        engine.tick()
    pytest.fail(f"Did not reach {stage}")


def assert_fault(status, source, code, stage):
    assert status.state == MachineState.FAULT
    assert status.stage == stage
    assert status.fault is not None
    assert status.fault.source is source
    assert status.fault.code is code
    assert status.fault.stage is stage
    assert status.fault.elapsed_seconds == status.elapsed_seconds
    assert status.outputs == CycleOutputs()


def assert_output_compatibility(status):
    outputs = status.outputs
    assert sum(
        (outputs.inlet_valve_active, outputs.drain_pump_active,
         outputs.heater_active, outputs.motor_drive_enabled)
    ) <= 1

    if outputs.inlet_valve_active:
        assert status.stage in (CycleStage.WASH_FILL, CycleStage.RINSE_FILL)
    if outputs.drain_pump_active:
        assert status.stage in (CycleStage.WASH_DRAIN, CycleStage.RINSE_DRAIN)
    if outputs.heater_active:
        assert status.stage == CycleStage.WASH_HEAT
    if outputs.inlet_valve_active or outputs.drain_pump_active or outputs.heater_active:
        assert status.readings.spin_speed_rpm == 0
    if outputs.motor_drive_enabled:
        assert status.readings.door_closed and status.readings.door_locked
        if status.stage in (CycleStage.SPIN, CycleStage.SPIN_STOP):
            assert status.readings.water_level_percent == 0


@pytest.mark.parametrize("weight,target", [(2, 35), (5, 50), (9, 65)])
def test_complete_cycle_adapts_wash_and_rinse_water_to_load(weight, target):
    _, engine = make_cycle(weight_kg=weight)
    history = run_cycle(engine)
    stages = [status.stage for status in history if status.stage_elapsed_seconds == 0]
    rinse = [
        CycleStage.RINSE_FILL, CycleStage.RINSE_AGITATE, CycleStage.RINSE_STOP,
        CycleStage.RINSE_DRAIN,
    ]
    expected = [
        CycleStage.WASH_FILL, CycleStage.WASH_HEAT, CycleStage.WASH_AGITATE,
        CycleStage.WASH_STOP, CycleStage.WASH_DRAIN,
        *rinse, *rinse, CycleStage.SPIN, CycleStage.SPIN_STOP, CycleStage.COOL_DOWN,
        CycleStage.COMPLETE,
    ]
    assert stages == expected

    assert [status.elapsed_seconds for status in history] == list(range(len(history)))
    for status in history:
        assert_output_compatibility(status)
        if status.stage in (CycleStage.WASH_FILL, CycleStage.RINSE_FILL):
            assert status.water_target_percent == target
        if status.stage in (CycleStage.WASH_AGITATE, CycleStage.RINSE_AGITATE):
            assert status.readings.water_level_percent == target
        if status.stage == CycleStage.WASH_FILL:
            assert status.state == MachineState.PREPARING
        elif status.stage != CycleStage.COMPLETE:
            assert status.state == MachineState.RUNNING
        if status.stage != CycleStage.COMPLETE:
            assert status.readings.door_locked

    final = history[-1]
    assert final.state == MachineState.COMPLETED
    assert final.rinses_completed == 2
    assert final.readings.water_level_percent == 0
    assert final.readings.spin_speed_rpm == 0
    assert final.readings.water_temperature_c <= SHORT_PROGRAM.max_unlock_temperature_c
    assert not final.readings.door_locked
    assert final.fault is None
    assert final.outputs == CycleOutputs()
    assert engine.tick() == final


def test_deterministic_ticks_ramp_hold_brake_and_cool():
    _, first = make_cycle()
    _, second = make_cycle()
    history = run_cycle(first)
    assert history == run_cycle(second)

    spin_speeds = [
        status.readings.spin_speed_rpm for status in history if status.stage == CycleStage.SPIN
    ]
    stop_speeds = [
        status.readings.spin_speed_rpm for status in history if status.stage == CycleStage.SPIN_STOP
    ]
    assert spin_speeds == [0, 100, 200, 300, 350, 350, 350]
    assert stop_speeds == [350, 200, 50]
    cooling = [status for status in history if status.stage == CycleStage.COOL_DOWN]
    assert [status.readings.water_temperature_c for status in cooling] == [52, 50, 48, 46, 44, 42, 40]
    assert all(status.readings.door_locked and status.outputs == CycleOutputs() for status in cooling)
    assert history[-1].readings.water_temperature_c == 38


@pytest.mark.parametrize("rinse_count", [0, 1, 3, 5])
def test_cold_program_runs_configured_rinses_without_heat(rinse_count):
    _, engine = make_cycle()
    history = run_cycle(engine, replace(SHORT_PROGRAM, target_temperature_c=None, rinse_count=rinse_count))
    final = history[-1]
    assert final.state == MachineState.COMPLETED
    assert final.rinses_completed == rinse_count
    assert sum(
        status.stage == CycleStage.RINSE_FILL and status.stage_elapsed_seconds == 0
        for status in history
    ) == rinse_count
    assert all(
        status.stage != CycleStage.WASH_HEAT
        and not status.outputs.heater_active
        and status.readings.water_temperature_c == 25
        for status in history
    )


@pytest.mark.parametrize(
    "name,value",
    [
        ("target_temperature_c", True), ("target_temperature_c", 0),
        ("target_temperature_c", 91), ("target_temperature_c", float("nan")),
        ("wash_duration_seconds", 0), ("wash_duration_seconds", 3601),
        ("wash_speed_rpm", 121), ("rinse_count", -1), ("rinse_count", 6),
        ("rinse_count", 1.0), ("rinse_duration_seconds", 0), ("rinse_speed_rpm", False),
        ("spin_duration_seconds", 0), ("spin_speed_rpm", 1201),
        ("min_agitation_water_percent", 0), ("min_agitation_water_percent", 36),
        ("max_spin_water_percent", 5.01), ("max_spin_water_percent", float("inf")),
        ("max_unlock_water_percent", 2.01), ("max_unlock_water_percent", -0.1),
        ("max_unlock_temperature_c", 24), ("max_unlock_temperature_c", 46),
        ("cycle_timeout_seconds", 0), ("cycle_timeout_seconds", 43201),
    ],
)
def test_invalid_program_parameters(name, value):
    with pytest.raises(ValueError, match=name):
        replace(SHORT_PROGRAM, **{name: value})


def test_program_and_status_are_immutable():
    _, engine = make_cycle()
    with pytest.raises(FrozenInstanceError):
        SHORT_PROGRAM.rinse_count = 4
    status = engine.start(SHORT_PROGRAM)
    with pytest.raises(FrozenInstanceError):
        status.stage = CycleStage.SPIN
    assert engine.status.stage == CycleStage.WASH_FILL


@pytest.mark.parametrize("weight", [0, 9.01])
def test_load_rejected_before_any_outputs(weight):
    _, engine = make_cycle(weight_kg=weight)
    with pytest.raises(ValueError, match="load"):
        engine.start(SHORT_PROGRAM)
    assert engine.status.state == MachineState.IDLE
    assert engine.status.outputs == CycleOutputs()


@pytest.mark.parametrize("closed,locked", [(False, False), (False, True), (True, False)])
def test_door_closed_and_lock_feedback_are_independent_start_requirements(closed, locked):
    sensors, engine = make_cycle(door_closed=closed, door_locked=locked)
    with pytest.raises(ValueError, match="lock confirmation"):
        engine.start(SHORT_PROGRAM)
    assert engine.status.stage == CycleStage.IDLE
    assert sensors.read().door_locked is locked
    assert engine.status.outputs == CycleOutputs()


@pytest.mark.parametrize(
    "stage,reading,code",
    [
        (CycleStage.WASH_FILL, "door_locked", CycleFaultCode.DOOR_UNLOCKED),
        (CycleStage.WASH_HEAT, "door_closed", CycleFaultCode.DOOR_OPEN),
        (CycleStage.WASH_AGITATE, "door_locked", CycleFaultCode.DOOR_UNLOCKED),
        (CycleStage.SPIN_STOP, "door_closed", CycleFaultCode.DOOR_OPEN),
    ],
)
def test_lost_door_feedback_inhibits_output_before_the_next_tick(stage, reading, code):
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    advance_to(engine, stage)
    assert engine.status.outputs != CycleOutputs()
    before = sensors.update(**{reading: False})

    assert engine.status.outputs == CycleOutputs()
    assert_fault(engine.tick(), FaultSource.CYCLE, code, stage)
    assert sensors.read() == before


@pytest.mark.parametrize(
    "stage,deadline,code",
    [
        (CycleStage.WASH_FILL, FILL_TIMEOUT, WaterFault.FILL_TIMEOUT),
        (CycleStage.WASH_DRAIN, DRAIN_TIMEOUT, WaterFault.DRAIN_TIMEOUT),
        (CycleStage.RINSE_FILL, FILL_TIMEOUT, WaterFault.FILL_TIMEOUT),
        (CycleStage.RINSE_DRAIN, DRAIN_TIMEOUT, WaterFault.DRAIN_TIMEOUT),
    ],
)
def test_child_flow_deadline_propagates(stage, deadline, code):
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    before = advance_to(engine, stage)
    for _ in range(deadline - 1):
        status = engine.tick(flow_available=False)
        assert status.stage == stage
        assert status.fault is None
        assert status.readings.water_level_percent == before.readings.water_level_percent

    failed = engine.tick(flow_available=False)
    assert_fault(failed, FaultSource.WATER, code, stage)
    assert failed.stage_elapsed_seconds == deadline
    assert sensors.read().door_locked
    assert engine.tick().fault == failed.fault


def test_child_heat_deadline_propagates():
    _, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    before = advance_to(engine, CycleStage.WASH_HEAT)
    for _ in range(HEATING_TIMEOUT_SECONDS - 1):
        status = engine.tick(heat_available=False)
        assert status.stage == CycleStage.WASH_HEAT
        assert status.readings.water_temperature_c == before.readings.water_temperature_c
        assert status.fault is None
    assert_fault(
        engine.tick(heat_available=False), FaultSource.HEATER, HeatingFault.TIMEOUT, CycleStage.WASH_HEAT,
    )


def test_heater_inhibits_when_water_drops_and_reset_requires_safe_readings():
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    advance_to(engine, CycleStage.WASH_HEAT)
    before = sensors.update(water_level_percent=19, water_temperature_c=48)
    assert engine.status.outputs == CycleOutputs()
    failed = engine.tick()
    assert_fault(failed, FaultSource.HEATER, HeatingFault.INSUFFICIENT_WATER, CycleStage.WASH_HEAT)
    assert failed.readings == before

    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()
    sensors.update(water_level_percent=0)
    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()
    sensors.update(water_temperature_c=38, leakage_detected=True)
    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()
    assert engine.status.fault == failed.fault
    assert sensors.read().door_locked

    sensors.update(leakage_detected=False)
    reset = engine.reset()
    assert reset.state == MachineState.IDLE
    assert reset.fault is None
    assert not reset.readings.door_locked
    with pytest.raises(ValueError, match="lock confirmation"):
        engine.start(SHORT_PROGRAM)
    sensors.update(door_locked=True)
    assert engine.start(SHORT_PROGRAM).stage == CycleStage.WASH_FILL


@pytest.mark.parametrize(
    "stage,deadline,code",
    [
        (CycleStage.WASH_AGITATE, MOTOR_RAMP_TIMEOUT_SECONDS, MotorFault.RAMP_TIMEOUT),
        (CycleStage.WASH_STOP, MOTOR_STOP_TIMEOUT_SECONDS, MotorFault.STOP_TIMEOUT),
    ],
)
def test_child_motor_deadlines_propagate(stage, deadline, code):
    _, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    before = advance_to(engine, stage)
    for _ in range(deadline - 1):
        status = engine.tick(speed_change_available=False)
        assert status.stage == stage
        assert status.fault is None
        assert status.readings.spin_speed_rpm == before.readings.spin_speed_rpm
    failed = engine.tick(speed_change_available=False)
    assert_fault(failed, FaultSource.MOTOR, code, stage)
    assert failed.stage_elapsed_seconds == deadline
    assert failed.readings.door_locked


def test_uncommanded_motion_blocks_fill_and_coasts_with_fault_latched():
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    before = sensors.update(spin_speed_rpm=125)
    assert engine.status.outputs == CycleOutputs()

    failed = engine.tick()
    assert_fault(failed, FaultSource.MOTOR, MotorFault.UNEXPECTED_MOTION, CycleStage.WASH_FILL)
    assert failed.readings == before
    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()

    assert [engine.tick(speed_change_available=False).readings.spin_speed_rpm for _ in range(3)] == [75, 25, 0]
    assert engine.status.fault == failed.fault
    assert engine.status.readings.door_locked
    assert engine.reset().state == MachineState.IDLE


def test_start_with_moving_drum_faults_before_opening_inlet():
    _, engine = make_cycle(spin_speed_rpm=100)
    failed = engine.start(SHORT_PROGRAM)
    assert_fault(failed, FaultSource.MOTOR, MotorFault.UNEXPECTED_MOTION, CycleStage.IDLE)


def test_motor_overspeed_propagates_and_does_not_brake_with_drive():
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    advance_to(engine, CycleStage.SPIN)
    sensors.update(spin_speed_rpm=1201)
    assert engine.status.outputs == CycleOutputs()
    failed = engine.tick()
    assert_fault(failed, FaultSource.MOTOR, MotorFault.OVERSPEED, CycleStage.SPIN)
    coast = engine.tick()
    assert coast.readings.spin_speed_rpm == 1151
    assert coast.outputs == CycleOutputs()


@pytest.mark.parametrize("stage", [CycleStage.SPIN, CycleStage.SPIN_STOP])
def test_water_above_spin_limit_cuts_drive_while_ramping_and_braking(stage):
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    status = advance_to(engine, stage)
    if stage == CycleStage.SPIN:
        status = engine.tick()
    speed = status.readings.spin_speed_rpm
    assert speed > 0 and status.outputs.motor_drive_enabled

    sensors.update(water_level_percent=1)
    assert engine.status.outputs == CycleOutputs()
    failed = engine.tick()
    assert_fault(failed, FaultSource.CYCLE, CycleFaultCode.SPIN_WATER_HIGH, stage)
    assert failed.readings.spin_speed_rpm == speed
    assert failed.readings.door_locked
    for _ in range(8):
        coast = engine.tick()
        assert coast.outputs == CycleOutputs()
        assert coast.fault == failed.fault
    assert coast.readings.spin_speed_rpm == 0
    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()


def test_configurable_spin_and_release_water_limits_are_inclusive():
    sensors, engine = make_cycle()
    program = replace(SHORT_PROGRAM, max_spin_water_percent=2, max_unlock_water_percent=2)
    engine.start(program)
    advance_to(engine, CycleStage.SPIN)
    sensors.update(water_level_percent=2)
    status = engine.tick()
    assert status.outputs.motor_drive_enabled
    advance_to(engine, CycleStage.COOL_DOWN)
    for _ in range(20):
        status = engine.tick()
        if status.state in TERMINAL:
            break
    assert status.state == MachineState.COMPLETED
    assert status.readings.water_level_percent == 2
    assert not status.readings.door_locked


def test_water_above_release_limit_blocks_cycle_completion():
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    advance_to(engine, CycleStage.COOL_DOWN)
    sensors.update(water_level_percent=1, water_temperature_c=35)
    failed = engine.tick()
    assert_fault(failed, FaultSource.CYCLE, CycleFaultCode.COMPLETION_WATER_HIGH, CycleStage.COOL_DOWN)
    assert failed.readings.door_locked
    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()


@pytest.mark.parametrize(
    "reading,code",
    [
        ({"leakage_detected": True}, CycleFaultCode.LEAKAGE),
        ({"water_level_percent": 81}, CycleFaultCode.OVERFLOW),
        ({"water_temperature_c": 95}, CycleFaultCode.OVERHEAT),
        ({"weight_kg": 9.1}, CycleFaultCode.INVALID_LOAD),
        ({"water_level_percent": 19}, CycleFaultCode.AGITATION_WATER_LOW),
    ],
)
def test_unsafe_feedback_during_agitation_inhibits_drive_and_holds_lock(reading, code):
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    advance_to(engine, CycleStage.WASH_AGITATE)
    engine.tick()
    sensors.update(**reading)
    assert engine.status.outputs == CycleOutputs()
    failed = engine.tick()
    assert_fault(failed, FaultSource.CYCLE, code, CycleStage.WASH_AGITATE)
    assert failed.readings.spin_speed_rpm == SHORT_PROGRAM.wash_speed_rpm
    assert failed.readings.door_locked


def test_changed_fill_and_heating_endpoints_are_rechecked():
    sensors, engine = make_cycle(water_level_percent=50, water_temperature_c=52)
    engine.start(SHORT_PROGRAM)
    sensors.update(water_level_percent=40)
    restarted_fill = engine.tick()
    assert restarted_fill.stage == CycleStage.WASH_FILL
    assert restarted_fill.outputs.inlet_valve_active
    advance_to(engine, CycleStage.WASH_HEAT)
    sensors.update(water_temperature_c=48)
    restarted_heat = engine.tick()
    assert restarted_heat.stage == CycleStage.WASH_HEAT
    assert restarted_heat.outputs.heater_active
    assert advance_to(engine, CycleStage.WASH_AGITATE).readings.water_temperature_c == 52


def test_spin_waits_for_drain_to_reach_zero():
    sensors, engine = make_cycle()
    engine.start(replace(SHORT_PROGRAM, rinse_count=0))
    advance_to(engine, CycleStage.WASH_DRAIN)
    sensors.update(water_level_percent=12)
    waiting = engine.tick(flow_available=False)
    assert waiting.stage == CycleStage.WASH_DRAIN
    assert waiting.readings.water_level_percent == 12
    draining = engine.tick()
    assert draining.stage == CycleStage.WASH_DRAIN
    assert draining.readings.water_level_percent == 2
    spinning = engine.tick()
    assert spinning.stage == CycleStage.SPIN
    assert spinning.readings.water_level_percent == 0


def test_invalid_lifecycle_operations_leave_progress_unchanged():
    _, engine = make_cycle()
    with pytest.raises(RuntimeError, match="Only a faulted or completed"):
        engine.reset()
    with pytest.raises(TypeError, match="WashingProgram"):
        engine.start({})
    running = engine.start(SHORT_PROGRAM)
    with pytest.raises(RuntimeError, match="Reset the cycle"):
        engine.start(SHORT_PROGRAM)
    with pytest.raises(RuntimeError, match="Only a faulted or completed"):
        engine.reset()
    with pytest.raises(ValueError, match="heat_available"):
        engine.tick(heat_available=1)
    assert engine.status == running

    advance_to(engine, CycleStage.COOL_DOWN)
    for _ in range(20):
        if engine.tick().state in TERMINAL:
            break
    assert engine.status.state == MachineState.COMPLETED
    with pytest.raises(RuntimeError, match="Reset the cycle"):
        engine.start(SHORT_PROGRAM)
    assert engine.reset().stage == CycleStage.IDLE


def test_cycle_timeout_cuts_drive_and_preserves_fault_during_coast():
    _, engine = make_cycle(water_level_percent=50)
    program = replace(SHORT_PROGRAM, target_temperature_c=None, cycle_timeout_seconds=2)
    engine.start(program)
    assert engine.tick().stage == CycleStage.WASH_AGITATE
    failed = engine.tick()
    assert_fault(failed, FaultSource.CYCLE, CycleFaultCode.TIMEOUT, CycleStage.WASH_AGITATE)
    assert failed.elapsed_seconds == 2
    assert failed.readings.spin_speed_rpm == 60
    assert failed.readings.door_locked
    for expected in (10, 0):
        coast = engine.tick()
        assert coast.elapsed_seconds == 2
        assert coast.fault == failed.fault
        assert coast.readings.spin_speed_rpm == expected


def test_completion_on_timeout_tick_succeeds_but_earlier_deadline_holds_lock():
    _, reference = make_cycle()
    duration = run_cycle(reference)[-1].elapsed_seconds

    _, exact = make_cycle()
    completed = run_cycle(exact, replace(SHORT_PROGRAM, cycle_timeout_seconds=duration))[-1]
    assert completed.state == MachineState.COMPLETED
    assert completed.elapsed_seconds == duration
    assert not completed.readings.door_locked

    _, early = make_cycle()
    failed = run_cycle(early, replace(SHORT_PROGRAM, cycle_timeout_seconds=duration - 1))[-1]
    assert_fault(failed, FaultSource.CYCLE, CycleFaultCode.TIMEOUT, CycleStage.COOL_DOWN)
    assert failed.readings.door_locked


def test_unexpected_motion_during_cooling_prevents_release():
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    advance_to(engine, CycleStage.COOL_DOWN)
    sensors.update(spin_speed_rpm=70, water_temperature_c=38)

    failed = engine.tick()
    assert_fault(failed, FaultSource.MOTOR, MotorFault.UNEXPECTED_MOTION, CycleStage.COOL_DOWN)
    assert failed.readings.door_locked
    assert failed.readings.spin_speed_rpm == 70
    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()
    assert engine.tick().readings.spin_speed_rpm == 20
    assert engine.tick().readings.spin_speed_rpm == 0
    assert engine.status.fault == failed.fault
    assert engine.status.readings.door_locked


@pytest.mark.parametrize(
    "stage,override,availability,deadline,source,code,next_stage",
    [
        (
            CycleStage.WASH_FILL, {"water_level_percent": 49}, "flow_available",
            FILL_TIMEOUT, FaultSource.WATER, WaterFault.FILL_TIMEOUT, CycleStage.WASH_HEAT,
        ),
        (
            CycleStage.WASH_HEAT, {"water_temperature_c": 51}, "heat_available",
            HEATING_TIMEOUT_SECONDS, FaultSource.HEATER, HeatingFault.TIMEOUT,
            CycleStage.WASH_AGITATE,
        ),
    ],
)
@pytest.mark.parametrize("recovers_on_deadline", [False, True])
def test_endpoint_retry_keeps_original_stage_deadline(
    stage, override, availability, deadline, source, code, next_stage, recovers_on_deadline
):
    sensors, engine = make_cycle(water_level_percent=50)
    if stage == CycleStage.WASH_HEAT:
        sensors.update(water_temperature_c=52)
    engine.start(SHORT_PROGRAM)
    ready = advance_to(engine, stage)
    sensors.update(**override)

    stalled = {availability: False}
    for elapsed in range(1, deadline):
        status = engine.tick(**stalled)
        assert status.stage == stage and status.fault is None
        assert status.stage_elapsed_seconds == elapsed
    status = engine.tick(**{availability: recovers_on_deadline})
    assert status.elapsed_seconds == ready.elapsed_seconds + deadline
    if recovers_on_deadline:
        assert status.stage == next_stage and status.fault is None
    else:
        assert_fault(status, source, code, stage)


def test_expired_cycle_does_not_enter_a_new_stage():
    _, engine = make_cycle(water_level_percent=45)
    engine.start(replace(SHORT_PROGRAM, cycle_timeout_seconds=1))

    failed = engine.tick()
    assert_fault(failed, FaultSource.CYCLE, CycleFaultCode.TIMEOUT, CycleStage.WASH_FILL)
    assert failed.elapsed_seconds == failed.stage_elapsed_seconds == 1
    assert failed.readings.water_level_percent == 50
    assert failed.readings.water_temperature_c == 25
    assert failed.readings.door_locked


@pytest.mark.parametrize("stage", [CycleStage.WASH_AGITATE, CycleStage.RINSE_AGITATE, CycleStage.SPIN])
def test_recurring_speed_drift_cannot_extend_the_motor_stage_deadline(stage):
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    settings = {
        CycleStage.WASH_AGITATE: (SHORT_PROGRAM.wash_speed_rpm, SHORT_PROGRAM.wash_duration_seconds),
        CycleStage.RINSE_AGITATE: (SHORT_PROGRAM.rinse_speed_rpm, SHORT_PROGRAM.rinse_duration_seconds),
        CycleStage.SPIN: (SHORT_PROGRAM.spin_speed_rpm, SHORT_PROGRAM.spin_duration_seconds),
    }
    speed, duration = settings[stage]
    limit = MOTOR_RAMP_TIMEOUT_SECONDS + duration
    advance_to(engine, stage)
    for second in range(1, limit + 1):
        sensors.update(spin_speed_rpm=speed - 1)
        status = engine.tick()
        assert status.stage_elapsed_seconds == second
        assert status.readings.spin_speed_rpm == speed
        if second < limit:
            assert status.stage == stage and status.fault is None

    assert status.state == MachineState.FAULT
    assert_fault(status, FaultSource.CYCLE, CycleFaultCode.MOTOR_STAGE_TIMEOUT, stage)
    assert status.readings.door_locked


def test_motor_stage_can_finish_dwell_on_its_deadline():
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    ready = advance_to(engine, CycleStage.WASH_AGITATE)
    speed = SHORT_PROGRAM.wash_speed_rpm
    assert engine.tick().readings.spin_speed_rpm == speed
    for _ in range(MOTOR_RAMP_TIMEOUT_SECONDS - 1):
        sensors.update(spin_speed_rpm=speed - 1)
        assert engine.tick().stage == CycleStage.WASH_AGITATE

    for _ in range(SHORT_PROGRAM.wash_duration_seconds - 1):
        assert engine.tick().stage == CycleStage.WASH_AGITATE
    stopping = engine.tick()
    assert stopping.fault is None
    assert stopping.stage == CycleStage.WASH_STOP
    assert stopping.elapsed_seconds == (
        ready.elapsed_seconds + MOTOR_RAMP_TIMEOUT_SECONDS + SHORT_PROGRAM.wash_duration_seconds
    )


def test_fault_reset_requires_recovering_an_overloaded_drum():
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    sensors.update(weight_kg=10)
    failed = engine.tick()
    assert_fault(failed, FaultSource.CYCLE, CycleFaultCode.INVALID_LOAD, CycleStage.WASH_FILL)

    with pytest.raises(RuntimeError, match="overload"):
        engine.reset()
    assert engine.status == failed

    sensors.update(weight_kg=0)
    assert engine.reset().state == MachineState.IDLE
    assert not sensors.read().door_locked


def test_start_rejects_a_program_that_bypasses_validation():
    class UnvalidatedProgram(WashingProgram):
        def __post_init__(self):
            pass

    _, engine = make_cycle()
    before = engine.status
    with pytest.raises(TypeError, match="WashingProgram"):
        engine.start(UnvalidatedProgram(wash_speed_rpm=0, rinse_count=-1))
    assert engine.status == before


@pytest.mark.parametrize("stage", [stage for stage in CycleStage if stage not in (
    CycleStage.IDLE, CycleStage.COMPLETE,
)])
def test_lock_confirmation_loss_latches_in_every_active_stage(stage):
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    advance_to(engine, stage)
    before = sensors.update(door_locked=False)

    assert engine.status.outputs == CycleOutputs()
    failed = engine.tick()
    assert_fault(failed, FaultSource.CYCLE, CycleFaultCode.DOOR_UNLOCKED, stage)
    assert failed.readings == before


def test_secondary_motion_and_leak_cannot_overwrite_primary_water_fault():
    sensors, engine = make_cycle()
    engine.start(SHORT_PROGRAM)
    for _ in range(FILL_TIMEOUT):
        failed = engine.tick(flow_available=False)
    assert_fault(failed, FaultSource.WATER, WaterFault.FILL_TIMEOUT, CycleStage.WASH_FILL)

    sensors.update(spin_speed_rpm=70, leakage_detected=True)
    assert engine.tick().fault == failed.fault
    assert engine.tick().readings.spin_speed_rpm == 20
    stationary = engine.tick()
    assert stationary.readings.spin_speed_rpm == 0
    assert stationary.fault == failed.fault
    assert stationary.elapsed_seconds == FILL_TIMEOUT
    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()


def test_independent_cycle_instances_progress_and_fault_in_isolation():
    first_sensors, first = make_cycle(weight_kg=2)
    second_sensors, second = make_cycle(weight_kg=9)
    first.start(SHORT_PROGRAM)
    second_started = second.start(SHORT_PROGRAM)
    assert first.tick().readings.water_level_percent == 5
    assert second.status == second_started
    assert second_started.water_target_percent == 65
    assert first.status.water_target_percent == 35

    first_sensors.update(door_locked=False)
    assert first.tick().state == MachineState.FAULT
    assert second.tick().stage == CycleStage.WASH_FILL
    assert second_sensors.read().door_locked
    assert second.status.elapsed_seconds == 1


@pytest.mark.parametrize(
    "name,value",
    [
        ("target_temperature_c", "52"),
        ("target_temperature_c", float("inf")),
        ("wash_duration_seconds", True),
        ("wash_duration_seconds", -1),
        ("spin_speed_rpm", float("nan")),
        ("min_agitation_water_percent", False),
        ("max_spin_water_percent", float("nan")),
        ("max_unlock_water_percent", True),
        ("max_unlock_temperature_c", float("-inf")),
        ("cycle_timeout_seconds", 1.0),
    ],
)
def test_program_rejects_invalid_number_types_and_nonfinite_values(name, value):
    with pytest.raises(ValueError, match=name):
        replace(SHORT_PROGRAM, **{name: value})

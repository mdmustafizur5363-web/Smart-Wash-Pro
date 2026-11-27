import pytest

from backend.app.machine.heating import HeatingState, WaterHeatingEngine
from backend.app.machine.load_detection import MAX_LOAD_KG
from backend.app.machine.motor import (
    MAX_MOTOR_SPEED_RPM,
    MOTOR_RAMP_TIMEOUT_SECONDS,
    MOTOR_STOP_TIMEOUT_SECONDS,
    MotorFault,
    MotorSimulationEngine,
    MotorState,
)
from backend.app.machine.sensors import VirtualSensorEngine
from backend.app.machine.water_management import WaterManagementEngine, WaterState


@pytest.fixture
def motor():
    sensors = VirtualSensorEngine()
    sensors.update(door_closed=True, door_locked=True)
    return sensors, MotorSimulationEngine(sensors)


def test_motor_ramp_run_and_controlled_stop(motor):
    sensors, engine = motor
    assert engine.tick() == MotorState.IDLE
    assert engine.start(260) == MotorState.RAMPING
    assert engine.target_speed_rpm == 260
    assert engine.drive_enabled
    assert sensors.read().spin_speed_rpm == 0

    for speed in (100, 200):
        assert engine.tick() == MotorState.RAMPING
        assert sensors.read().spin_speed_rpm == speed

    assert engine.tick() == MotorState.RUNNING
    assert sensors.read().spin_speed_rpm == 260
    assert engine.tick() == MotorState.RUNNING
    assert engine.elapsed_seconds == 3

    assert engine.stop() == MotorState.STOPPING
    assert engine.target_speed_rpm == 0
    assert engine.tick() == MotorState.STOPPING
    assert sensors.read().spin_speed_rpm == 110
    assert engine.stop() == MotorState.STOPPING
    assert engine.elapsed_seconds == 1
    assert engine.tick() == MotorState.IDLE
    assert sensors.read().spin_speed_rpm == 0
    assert not engine.drive_enabled


@pytest.mark.parametrize("target", [1, MAX_MOTOR_SPEED_RPM])
def test_motor_accepts_target_boundaries(motor, target):
    sensors, engine = motor
    sensors.update(weight_kg=MAX_LOAD_KG)
    assert engine.start(target) == MotorState.RAMPING
    for _ in range(MOTOR_RAMP_TIMEOUT_SECONDS):
        engine.tick()

    assert engine.state == MotorState.RUNNING
    assert sensors.read().spin_speed_rpm == target


@pytest.mark.parametrize("target", [False, True, -1, 0, MAX_MOTOR_SPEED_RPM + 1, 25.0, "25"])
def test_invalid_target_does_not_enable_motor(motor, target):
    _, engine = motor
    with pytest.raises(ValueError, match="Motor target"):
        engine.start(target)
    assert engine.state == MotorState.IDLE
    assert engine.fault is None
    assert not engine.drive_enabled


@pytest.mark.parametrize(
    "door_closed,door_locked,fault",
    [
        (False, False, MotorFault.DOOR_OPEN),
        (False, True, MotorFault.DOOR_OPEN),
        (True, False, MotorFault.DOOR_UNLOCKED),
    ],
)
def test_door_closed_and_lock_confirmation_are_independent(
    motor, door_closed, door_locked, fault
):
    sensors, engine = motor
    sensors.update(door_closed=door_closed, door_locked=door_locked)
    assert engine.start(60) == MotorState.FAULT
    assert engine.fault == fault
    assert sensors.read().spin_speed_rpm == 0
    assert not engine.drive_enabled


@pytest.mark.parametrize(
    "changes,fault",
    [
        ({"leakage_detected": True}, MotorFault.LEAKAGE),
        ({"weight_kg": MAX_LOAD_KG + 0.1}, MotorFault.OVERLOAD),
        ({"spin_speed_rpm": MAX_MOTOR_SPEED_RPM + 1}, MotorFault.OVERSPEED),
        ({"spin_speed_rpm": 1}, MotorFault.UNEXPECTED_MOTION),
    ],
)
def test_unsafe_non_door_readings_at_start(motor, changes, fault):
    sensors, engine = motor
    before = sensors.update(**changes)
    assert engine.start(60) == MotorState.FAULT
    assert engine.fault == fault
    assert not engine.drive_enabled
    assert sensors.read() == before


@pytest.mark.parametrize("phase", [MotorState.RAMPING, MotorState.RUNNING, MotorState.STOPPING])
@pytest.mark.parametrize(
    "changes,fault",
    [
        ({"door_closed": False}, MotorFault.DOOR_OPEN),
        ({"door_locked": False}, MotorFault.DOOR_UNLOCKED),
        ({"leakage_detected": True}, MotorFault.LEAKAGE),
        ({"weight_kg": MAX_LOAD_KG + 0.1}, MotorFault.OVERLOAD),
        ({"spin_speed_rpm": MAX_MOTOR_SPEED_RPM + 1}, MotorFault.OVERSPEED),
    ],
)
def test_active_motor_safety_fault_disables_drive(motor, phase, changes, fault):
    sensors, engine = motor
    engine.start(200)
    engine.tick()
    if phase in (MotorState.RUNNING, MotorState.STOPPING):
        engine.tick()
    if phase == MotorState.STOPPING:
        engine.stop()
    assert engine.state == phase

    before = sensors.update(**changes)
    assert engine.tick() == MotorState.FAULT
    assert engine.fault == fault
    assert not engine.drive_enabled
    assert engine.target_speed_rpm == 0
    assert sensors.read() == before


def test_fault_coast_down_and_safe_stationary_reset(motor):
    sensors, engine = motor
    engine.start(100)
    engine.tick()
    sensors.update(door_locked=False)

    assert engine.stop() == MotorState.FAULT
    with pytest.raises(RuntimeError, match="stationary"):
        engine.reset()

    assert engine.tick(speed_change_available=False) == MotorState.FAULT
    assert sensors.read().spin_speed_rpm == 50
    assert engine.tick() == MotorState.FAULT
    assert sensors.read().spin_speed_rpm == 0
    with pytest.raises(RuntimeError, match="Unsafe"):
        engine.reset()
    sensors.update(door_locked=True, leakage_detected=True)

    assert engine.tick() == MotorState.FAULT
    assert engine.fault == MotorFault.DOOR_UNLOCKED
    assert engine.stop() == MotorState.FAULT
    with pytest.raises(RuntimeError, match="reset"):
        engine.start(60)
    with pytest.raises(RuntimeError, match="Unsafe"):
        engine.reset()

    sensors.update(leakage_detected=False)
    assert engine.reset() == MotorState.IDLE
    assert engine.fault is None
    assert engine.elapsed_seconds == 0
    assert engine.start(60) == MotorState.RAMPING


@pytest.mark.parametrize(
    "stopping,timeout,fault,completed_state,stalled_speed",
    [
        (False, MOTOR_RAMP_TIMEOUT_SECONDS, MotorFault.RAMP_TIMEOUT, MotorState.RUNNING, 0),
        (True, MOTOR_STOP_TIMEOUT_SECONDS, MotorFault.STOP_TIMEOUT, MotorState.IDLE, 100),
    ],
)
@pytest.mark.parametrize("speed_change_returns", [False, True])
def test_motor_deadlines(
    motor, stopping, timeout, fault, completed_state, stalled_speed, speed_change_returns
):
    sensors, engine = motor
    engine.start(100)
    pending = MotorState.RAMPING
    if stopping:
        engine.tick()
        pending = engine.stop()

    for _ in range(timeout - 1):
        assert engine.tick(speed_change_available=False) == pending

    assert engine.elapsed_seconds == timeout - 1
    assert sensors.read().spin_speed_rpm == stalled_speed
    engine.tick(speed_change_available=speed_change_returns)
    assert engine.elapsed_seconds == timeout
    if speed_change_returns:
        assert engine.state == completed_state
        assert engine.fault is None
        assert sensors.read().spin_speed_rpm == (0 if stopping else 100)
    else:
        assert engine.state == MotorState.FAULT
        assert engine.fault == fault
        assert not engine.drive_enabled
        assert sensors.read().spin_speed_rpm == stalled_speed


def test_running_motor_corrects_speed_drift_with_ramp_limits(motor):
    sensors, engine = motor
    engine.start(250)
    for _ in range(3):
        engine.tick()

    sensors.update(spin_speed_rpm=440)
    assert engine.tick() == MotorState.RAMPING
    assert sensors.read().spin_speed_rpm == 290
    assert engine.elapsed_seconds == 1
    assert engine.tick() == MotorState.RUNNING
    assert sensors.read().spin_speed_rpm == 250

    sensors.update(spin_speed_rpm=80)
    assert engine.tick() == MotorState.RAMPING
    assert sensors.read().spin_speed_rpm == 180
    assert engine.tick() == MotorState.RUNNING
    assert sensors.read().spin_speed_rpm == 250


def test_motor_rejects_conflicts_and_can_stop_before_first_tick(motor):
    sensors, engine = motor
    engine.start(200)
    with pytest.raises(RuntimeError, match="already active"):
        engine.start(300)
    with pytest.raises(RuntimeError, match="Stop the motor"):
        engine.reset()
    with pytest.raises(ValueError, match="boolean"):
        engine.tick(speed_change_available=0)

    assert engine.target_speed_rpm == 200
    assert engine.elapsed_seconds == 0
    assert sensors.read().spin_speed_rpm == 0
    assert engine.stop() == MotorState.IDLE
    assert engine.stop() == MotorState.IDLE
    assert not engine.drive_enabled


def test_fill_heating_and_motor_use_the_same_virtual_readings():
    sensors = VirtualSensorEngine()
    sensors.update(weight_kg=2, door_closed=True, door_locked=True)
    water = WaterManagementEngine(sensors)
    heat = WaterHeatingEngine(sensors)
    motor = MotorSimulationEngine(sensors)

    assert water.start_fill() == WaterState.FILLING
    for _ in range(7):
        water.tick()
    assert water.state == WaterState.FILLED

    assert heat.start(28) == HeatingState.HEATING
    assert motor.start(70) == MotorState.RAMPING
    heat.tick()
    motor.tick()
    assert heat.tick() == HeatingState.TARGET_REACHED
    assert motor.state == MotorState.RUNNING

    readings = sensors.read()
    assert readings.water_level_percent == 35
    assert readings.water_temperature_c == 28
    assert readings.spin_speed_rpm == 70
    assert readings.door_locked


@pytest.mark.parametrize(
    "reading,fault",
    [("door_closed", MotorFault.DOOR_OPEN), ("door_locked", MotorFault.DOOR_UNLOCKED)],
)
def test_motor_output_disables_before_tick_when_door_confirmation_is_lost(motor, reading, fault):
    sensors, engine = motor
    assert engine.start(200) == MotorState.RAMPING
    assert engine.tick() == MotorState.RAMPING
    assert engine.drive_enabled

    sensors.update(**{reading: False})
    assert not engine.drive_enabled
    with pytest.raises(RuntimeError, match="Stop the motor"):
        engine.reset()

    assert engine.tick() == MotorState.FAULT
    assert engine.fault == fault
    assert sensors.read().spin_speed_rpm == 100
    assert engine.tick() == MotorState.FAULT
    assert sensors.read().spin_speed_rpm == 50


@pytest.mark.parametrize(
    "speed,fault",
    [(75, MotorFault.UNEXPECTED_MOTION), (MAX_MOTOR_SPEED_RPM + 1, MotorFault.OVERSPEED)],
)
def test_idle_tick_latches_uncommanded_drum_motion(motor, speed, fault):
    sensors, engine = motor
    sensors.update(spin_speed_rpm=speed)

    assert engine.tick() == MotorState.FAULT
    assert engine.fault == fault
    assert not engine.drive_enabled
    assert sensors.read().spin_speed_rpm == speed
    with pytest.raises(RuntimeError, match="stationary"):
        engine.reset()

    assert engine.tick() == MotorState.FAULT
    assert 0 < sensors.read().spin_speed_rpm < speed


def test_braking_output_turns_off_at_observed_standstill(motor):
    sensors, engine = motor
    engine.start(100)
    assert engine.tick() == MotorState.RUNNING
    assert engine.stop() == MotorState.STOPPING
    assert engine.drive_enabled

    sensors.update(spin_speed_rpm=0)
    assert not engine.drive_enabled
    with pytest.raises(RuntimeError, match="Stop the motor"):
        engine.reset()

    assert engine.tick() == MotorState.IDLE
    assert engine.reset() == MotorState.IDLE

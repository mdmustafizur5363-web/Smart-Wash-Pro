import pytest

from backend.app.machine.sensors import VirtualSensorEngine

from backend.app.machine.water_management import (
    WaterManagementEngine,
    WaterState as S,
    WaterFault as F,
)


def create_engine(weight=4.5, level=0):
    sensors = VirtualSensorEngine()
    sensors.update(
        weight_kg=weight,
        water_level_percent=level,
        door_closed=True,
    )
    return sensors, WaterManagementEngine(sensors)


@pytest.mark.parametrize(
    "weight,target",
    [(2, 35), (4.5, 50), (8, 65)],
)
def test_adaptive_water_target(weight, target):
    sensors, water = create_engine(weight)

    assert water.start_fill() == S.FILLING
    assert water.target_level == target


@pytest.mark.parametrize("weight", [0, 12])
def test_invalid_load(weight):
    sensors, water = create_engine(weight)

    with pytest.raises(ValueError):
        water.start_fill()

    assert water.state == S.IDLE
    assert not water.inlet_valve_active


@pytest.mark.parametrize(
    "weight,target,ticks",
    [(2, 35, 7), (4.5, 50, 10), (8, 65, 13)],
)
def test_automatic_filling(weight, target, ticks):
    sensors, water = create_engine(weight)
    water.start_fill()

    for _ in range(ticks):
        assert water.inlet_valve_active
        assert not water.drain_pump_active
        water.tick()

    assert water.state == S.FILLED
    assert sensors.read().water_level_percent == target
    assert not water.inlet_valve_active


def test_automatic_draining():
    sensors, water = create_engine(level=65)
    water.start_drain()

    for _ in range(7):
        assert water.drain_pump_active
        assert not water.inlet_valve_active
        water.tick()

    assert water.state == S.DRAINED
    assert sensors.read().water_level_percent == 0
    assert not water.drain_pump_active


def test_already_filled():
    sensors, water = create_engine(level=50)

    assert water.start_fill() == S.FILLED
    assert not water.inlet_valve_active


def test_already_empty():
    sensors, water = create_engine()

    assert water.start_drain() == S.DRAINED
    assert not water.drain_pump_active


@pytest.mark.parametrize(
    "operation,level,seconds,expected",
    [
        ("start_fill", 0, 30, F.FILL_TIMEOUT),
        ("start_drain", 50, 20, F.DRAIN_TIMEOUT),
    ],
)
def test_flow_timeout(operation, level, seconds, expected):
    sensors, water = create_engine(level=level)
    getattr(water, operation)()

    for _ in range(seconds):
        water.tick(flow_available=False)

    assert water.state == S.FAULT
    assert water.fault == expected
    assert not water.inlet_valve_active
    assert not water.drain_pump_active
    assert sensors.read().water_level_percent == level


@pytest.mark.parametrize("operation", ["start_fill", "start_drain"])
@pytest.mark.parametrize(
    "changes,expected",
    [
        ({"leakage_detected": True}, F.LEAKAGE),
        ({"water_level_percent": 90}, F.OVERFLOW),
        ({"door_closed": False}, F.DOOR_OPEN),
    ],
)
def test_safety_fault_during_operation(
    operation, changes, expected
):
    sensors, water = create_engine(level=20)
    getattr(water, operation)()

    sensors.update(**changes)
    water.tick()

    assert water.state == S.FAULT
    assert water.fault == expected
    assert not water.inlet_valve_active
    assert not water.drain_pump_active


@pytest.mark.parametrize(
    "changes,expected",
    [
        ({"leakage_detected": True}, F.LEAKAGE),
        ({"water_level_percent": 90}, F.OVERFLOW),
        ({"door_closed": False}, F.DOOR_OPEN),
    ],
)
def test_unsafe_start(changes, expected):
    sensors, water = create_engine()
    sensors.update(**changes)

    assert water.start_fill() == S.FAULT
    assert water.fault == expected
    assert not water.inlet_valve_active


def test_prevent_conflicting_operations():
    sensors, water = create_engine()
    water.start_fill()

    with pytest.raises(RuntimeError):
        water.start_drain()

    assert water.state == S.FILLING
    assert not water.drain_pump_active


def test_fault_latching_and_reset():
    sensors, water = create_engine()
    water.start_fill()

    sensors.update(leakage_detected=True)
    water.tick()

    with pytest.raises(RuntimeError):
        water.reset()

    sensors.update(leakage_detected=False)

    with pytest.raises(RuntimeError):
        water.start_fill()

    assert water.reset() == S.IDLE
    assert water.fault is None


def test_idle_tick_preserves_level():
    sensors, water = create_engine(level=20)

    assert water.tick() == S.IDLE
    assert sensors.read().water_level_percent == 20


def test_invalid_flow_input():
    sensors, water = create_engine()
    water.start_fill()

    with pytest.raises(ValueError):
        water.tick(flow_available="false")

    assert water.elapsed_seconds == 0
    assert sensors.read().water_level_percent == 0


def test_stop_operation():
    sensors, water = create_engine()
    water.start_fill()
    water.tick()

    assert water.stop() == S.IDLE
    assert not water.inlet_valve_active
    assert not water.drain_pump_active

    water.tick()

    assert sensors.read().water_level_percent == 5


@pytest.mark.parametrize(
    "operation,output",
    [("start_fill", "inlet_valve_active"), ("start_drain", "drain_pump_active")],
)
def test_unsafe_reading_disables_flow_before_tick_and_stop_latches(operation, output):
    sensors, water = create_engine(level=20)
    getattr(water, operation)()
    assert getattr(water, output)

    sensors.update(leakage_detected=True)
    assert not getattr(water, output)
    with pytest.raises(RuntimeError, match="Stop water operation"):
        water.reset()

    assert water.stop() == S.FAULT
    assert water.fault == F.LEAKAGE
    assert sensors.read().water_level_percent == 20
    assert not water.inlet_valve_active
    assert not water.drain_pump_active
    with pytest.raises(RuntimeError, match="Unsafe"):
        water.reset()


@pytest.mark.parametrize(
    "operation,output,level,completed",
    [
        ("start_fill", "inlet_valve_active", 50, S.FILLED),
        ("start_drain", "drain_pump_active", 0, S.DRAINED),
    ],
)
def test_flow_output_turns_off_at_observed_target(operation, output, level, completed):
    sensors, water = create_engine(level=20)
    getattr(water, operation)()
    assert getattr(water, output)

    sensors.update(water_level_percent=level)
    assert not getattr(water, output)
    assert water.tick() == completed
    assert sensors.read().water_level_percent == level


@pytest.mark.parametrize(
    "operation,level,deadline,pending,completed,target",
    [
        ("start_fill", 45, 30, S.FILLING, S.FILLED, 50),
        ("start_drain", 10, 20, S.DRAINING, S.DRAINED, 0),
    ],
)
def test_flow_can_finish_on_the_deadline(operation, level, deadline, pending, completed, target):
    sensors, water = create_engine(level=level)
    assert getattr(water, operation)() == pending
    for _ in range(deadline - 1):
        assert water.tick(flow_available=False) == pending

    assert water.elapsed_seconds == deadline - 1
    assert sensors.read().water_level_percent == level
    assert water.tick() == completed
    assert water.elapsed_seconds == deadline
    assert water.fault is None
    assert sensors.read().water_level_percent == target


@pytest.mark.parametrize(
    "field,value",
    [("state", S.DRAINING), ("fault", None), ("target_level", 100.0), ("elapsed_seconds", -1)],
)
def test_water_engine_controls_its_state_and_limits(field, value):
    _, water = create_engine()
    assert water.start_fill() == S.FILLING
    with pytest.raises(AttributeError):
        setattr(water, field, value)

    assert water.state == S.FILLING
    assert water.fault is None
    assert water.target_level == 50
    assert water.elapsed_seconds == 0

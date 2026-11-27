import pytest

from backend.app.machine.heating import (
    HEATING_TIMEOUT_SECONDS,
    MAX_HEATING_TARGET_C,
    MIN_HEATING_WATER_PERCENT,
    OVERHEAT_C,
    HeatingFault,
    HeatingState,
    WaterHeatingEngine,
)
from backend.app.machine.sensors import VirtualSensorEngine
from backend.app.machine.water_management import (
    OVERFLOW_LEVEL,
    WaterManagementEngine,
    WaterState,
)


@pytest.fixture
def heating():
    sensors = VirtualSensorEngine()
    sensors.update(door_closed=True, water_level_percent=MIN_HEATING_WATER_PERCENT)
    return sensors, WaterHeatingEngine(sensors)


def test_heating_increments_and_clamps_to_target_at_minimum_water(heating):
    sensors, engine = heating
    assert engine.start(30.5) == HeatingState.HEATING
    assert engine.target_temperature_c == 30.5
    assert engine.heater_active

    for expected in (27.0, 29.0):
        assert engine.tick() == HeatingState.HEATING
        assert sensors.read().water_temperature_c == expected

    assert engine.tick() == HeatingState.TARGET_REACHED
    assert sensors.read().water_temperature_c == 30.5
    assert engine.elapsed_seconds == 3
    assert not engine.heater_active

    sensors.update(water_temperature_c=29.0)
    assert engine.tick() == HeatingState.TARGET_REACHED
    assert sensors.read().water_temperature_c == 29.0
    assert engine.elapsed_seconds == 3


def test_heating_at_upper_target_and_water_boundaries(heating):
    sensors, engine = heating
    sensors.update(
        water_temperature_c=MAX_HEATING_TARGET_C - 1,
        water_level_percent=OVERFLOW_LEVEL,
    )
    assert engine.start(MAX_HEATING_TARGET_C) == HeatingState.HEATING
    assert engine.tick() == HeatingState.TARGET_REACHED
    assert sensors.read().water_temperature_c == MAX_HEATING_TARGET_C


@pytest.mark.parametrize("target", [20, 25])
def test_start_at_or_above_target_does_not_heat(heating, target):
    sensors, engine = heating
    assert engine.start(target) == HeatingState.TARGET_REACHED
    assert engine.elapsed_seconds == 0
    assert sensors.read().water_temperature_c == 25.0
    assert not engine.heater_active


@pytest.mark.parametrize(
    "target", [False, True, 0, -1, MAX_HEATING_TARGET_C + 0.1, "40", float("nan"), float("inf")]
)
def test_invalid_target_preserves_idle_state(heating, target):
    sensors, engine = heating
    before = sensors.read()
    with pytest.raises(ValueError, match="Heating target"):
        engine.start(target)

    assert engine.state == HeatingState.IDLE
    assert engine.fault is None
    assert sensors.read() == before


@pytest.mark.parametrize("during_heating", [False, True])
@pytest.mark.parametrize(
    "changes,fault",
    [
        ({"water_level_percent": MIN_HEATING_WATER_PERCENT - 0.1}, HeatingFault.INSUFFICIENT_WATER),
        ({"water_level_percent": OVERFLOW_LEVEL + 0.1}, HeatingFault.OVERFLOW),
        ({"leakage_detected": True}, HeatingFault.LEAKAGE),
        ({"door_closed": False}, HeatingFault.DOOR_OPEN),
        ({"water_temperature_c": OVERHEAT_C}, HeatingFault.OVERHEAT),
    ],
)
def test_unsafe_readings_cut_heat_before_temperature_changes(
    heating, during_heating, changes, fault
):
    sensors, engine = heating
    if during_heating:
        engine.start(40)
    before = sensors.update(**changes)

    state = engine.tick() if during_heating else engine.start(40)
    assert state == HeatingState.FAULT
    assert engine.fault == fault
    assert not engine.heater_active
    assert engine.elapsed_seconds == 0
    assert sensors.read() == before


def test_fault_latches_until_safe_explicit_reset(heating):
    sensors, engine = heating
    sensors.update(water_level_percent=0)
    assert engine.start(40) == HeatingState.FAULT
    with pytest.raises(RuntimeError, match="Unsafe"):
        engine.reset()

    sensors.update(water_level_percent=MIN_HEATING_WATER_PERCENT)
    assert engine.tick() == HeatingState.FAULT
    assert engine.stop() == HeatingState.FAULT
    assert engine.fault == HeatingFault.INSUFFICIENT_WATER
    with pytest.raises(RuntimeError, match="reset"):
        engine.start(40)

    assert engine.reset() == HeatingState.IDLE
    assert engine.fault is None
    assert engine.target_temperature_c == 0.0
    assert engine.elapsed_seconds == 0
    assert engine.start(40) == HeatingState.HEATING


@pytest.mark.parametrize("heat_returns", [False, True])
def test_heating_deadline_with_stalled_temperature(heating, heat_returns):
    sensors, engine = heating
    engine.start(26)

    for _ in range(HEATING_TIMEOUT_SECONDS - 1):
        assert engine.tick(heat_available=False) == HeatingState.HEATING

    assert sensors.read().water_temperature_c == 25.0
    assert engine.elapsed_seconds == HEATING_TIMEOUT_SECONDS - 1
    engine.tick(heat_available=heat_returns)
    assert engine.elapsed_seconds == HEATING_TIMEOUT_SECONDS
    assert not engine.heater_active

    if heat_returns:
        assert engine.state == HeatingState.TARGET_REACHED
        assert engine.fault is None
        assert sensors.read().water_temperature_c == 26.0
    else:
        assert engine.state == HeatingState.FAULT
        assert engine.fault == HeatingFault.TIMEOUT
        assert sensors.read().water_temperature_c == 25.0


def test_heating_rejects_conflicts_and_stops_without_cooling(heating):
    sensors, engine = heating
    assert engine.tick() == HeatingState.IDLE
    engine.start(40)
    with pytest.raises(RuntimeError, match="already active"):
        engine.start(50)
    with pytest.raises(RuntimeError, match="Stop heating"):
        engine.reset()
    with pytest.raises(ValueError, match="boolean"):
        engine.tick(heat_available=1)

    assert engine.elapsed_seconds == 0
    assert engine.target_temperature_c == 40
    engine.tick()
    assert engine.stop() == HeatingState.IDLE
    assert engine.tick() == HeatingState.IDLE
    assert sensors.read().water_temperature_c == 27.0
    assert engine.reset() == HeatingState.IDLE


def test_draining_disables_heat_before_tick_and_stop_latches():
    sensors = VirtualSensorEngine()
    sensors.update(door_closed=True, water_level_percent=25)
    heat = WaterHeatingEngine(sensors)
    water = WaterManagementEngine(sensors)

    assert heat.start(40) == HeatingState.HEATING
    assert heat.heater_active
    assert water.start_drain() == WaterState.DRAINING
    assert water.tick() == WaterState.DRAINING

    assert sensors.read().water_level_percent == 15
    assert not heat.heater_active
    with pytest.raises(RuntimeError, match="Stop heating"):
        heat.reset()

    assert heat.stop() == HeatingState.FAULT
    assert heat.fault == HeatingFault.INSUFFICIENT_WATER
    assert heat.elapsed_seconds == 0
    assert sensors.read().water_temperature_c == 25.0
    with pytest.raises(RuntimeError, match="Unsafe"):
        heat.reset()


def test_heater_output_turns_off_at_observed_target(heating):
    sensors, engine = heating
    assert engine.start(40) == HeatingState.HEATING
    assert engine.heater_active

    sensors.update(water_temperature_c=40)
    assert not engine.heater_active
    assert engine.tick() == HeatingState.TARGET_REACHED
    assert sensors.read().water_temperature_c == 40

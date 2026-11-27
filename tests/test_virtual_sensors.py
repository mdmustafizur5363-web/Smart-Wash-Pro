from dataclasses import FrozenInstanceError

import pytest

from backend.app.machine.sensors import (
    SensorReadings,
    VirtualSensorEngine,
)


def test_default_readings():
    sensors = VirtualSensorEngine()
    readings = sensors.read()

    assert readings.weight_kg == 0.0
    assert readings.water_temperature_c == 25.0
    assert readings.water_level_percent == 0.0
    assert readings.spin_speed_rpm == 0
    assert readings.turbidity_value == 0.0
    assert readings.door_closed is False
    assert readings.leakage_detected is False
    assert readings.door_locked is False


def test_update_readings():
    sensors = VirtualSensorEngine()
    before = sensors.read()

    updated = sensors.update(
        weight_kg=4.5,
        water_temperature_c=40.0,
        water_level_percent=65.0,
        spin_speed_rpm=55,
        turbidity_value=0.35,
        door_closed=True,
        leakage_detected=True,
        door_locked=True,
    )

    assert updated.weight_kg == 4.5
    assert updated.water_temperature_c == 40.0
    assert updated.water_level_percent == 65.0
    assert updated.spin_speed_rpm == 55
    assert updated.turbidity_value == 0.35
    assert updated.door_closed is True
    assert updated.leakage_detected is True
    assert updated.door_locked is True

    assert before == SensorReadings()
    assert sensors.read() == updated


@pytest.mark.parametrize(
    "field,value",
    [
        ("weight_kg", -1),
        ("weight_kg", 21),
        ("weight_kg", float("nan")),
        ("water_temperature_c", -1),
        ("water_temperature_c", 101),
        ("water_level_percent", -1),
        ("water_level_percent", 101),
        ("spin_speed_rpm", -1),
        ("spin_speed_rpm", 2001),
        ("spin_speed_rpm", 1.5),
        ("turbidity_value", -0.1),
        ("turbidity_value", 1.1),
        ("turbidity_value", float("inf")),
        ("door_closed", 1),
        ("door_locked", 1),
        ("door_locked", "true"),
        ("leakage_detected", "false"),
    ],
)
def test_invalid_readings_preserve_state(
    field,
    value,
):
    sensors = VirtualSensorEngine()
    sensors.update(weight_kg=3.0)

    before = sensors.read()

    with pytest.raises(ValueError):
        sensors.update(**{field: value})

    assert sensors.read() == before


def test_reset_sensors():
    sensors = VirtualSensorEngine()

    sensors.update(
        weight_kg=5.0,
        water_temperature_c=60.0,
        door_closed=True,
    )

    assert sensors.reset() == SensorReadings()


def test_independent_sensor_instances():
    first = VirtualSensorEngine()
    second = VirtualSensorEngine()

    first.update(weight_kg=5.0)

    assert second.read().weight_kg == 0.0


def test_readings_are_immutable():
    sensors = VirtualSensorEngine()

    with pytest.raises(FrozenInstanceError):
        sensors.read().weight_kg = 5.0


def test_invalid_lock_update_does_not_apply_other_readings():
    sensors = VirtualSensorEngine()
    before = sensors.update(door_closed=True, door_locked=True, spin_speed_rpm=100)
    with pytest.raises(ValueError, match="door_locked"):
        sensors.update(door_closed=False, door_locked=None, spin_speed_rpm=0)

    assert sensors.read() is before


def test_sensor_reset_clears_independent_door_and_lock_readings():
    sensors = VirtualSensorEngine()
    sensors.update(door_closed=True, door_locked=True)
    readings = sensors.reset()

    assert not readings.door_closed
    assert not readings.door_locked

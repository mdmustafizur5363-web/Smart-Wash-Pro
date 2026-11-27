import pytest

from backend.app.machine.sensors import (
    SensorReadings,
    VirtualSensorEngine,
)

from backend.app.machine.load_detection import (
    LoadCategory as C,
    VirtualLoadDetector,
    assess_load,
)


@pytest.mark.parametrize(
    "weight,category,accepted",
    [
        (0, C.EMPTY, False),
        (0.01, C.LIGHT, True),
        (1, C.LIGHT, True),
        (3, C.LIGHT, True),
        (3.01, C.MEDIUM, True),
        (4.5, C.MEDIUM, True),
        (6, C.MEDIUM, True),
        (6.01, C.HEAVY, True),
        (9, C.HEAVY, True),
        (9.01, C.OVERLOAD, False),
        (20, C.OVERLOAD, False),
    ],
)
def test_load_classification(weight, category, accepted):
    readings = SensorReadings(weight_kg=weight)
    result = assess_load(readings)

    assert result.category == category
    assert result.load_accepted is accepted
    assert result.capacity_kg == 9.0


def test_capacity_utilization():
    result = assess_load(
        SensorReadings(weight_kg=4.5)
    )

    assert result.utilization_percent == 50.0
    assert result.remaining_capacity_kg == 4.5
    assert result.excess_weight_kg == 0.0


def test_overload_measurement():
    result = assess_load(
        SensorReadings(weight_kg=12)
    )

    assert result.category == C.OVERLOAD
    assert result.excess_weight_kg == 3.0
    assert result.remaining_capacity_kg == 0.0
    assert result.utilization_percent == 133.33


def test_detector_reads_latest_sensor_data():
    sensors = VirtualSensorEngine()
    detector = VirtualLoadDetector(sensors)

    assert detector.detect().category == C.EMPTY

    sensors.update(weight_kg=5)
    assert detector.detect().category == C.MEDIUM

    sensors.update(weight_kg=12)
    assert detector.detect().category == C.OVERLOAD

    sensors.update(weight_kg=8)
    assert detector.detect().load_accepted is True


def test_invalid_sensor_update_preserves_load():
    sensors = VirtualSensorEngine()
    detector = VirtualLoadDetector(sensors)

    sensors.update(weight_kg=5)
    before = detector.detect()

    with pytest.raises(ValueError):
        sensors.update(weight_kg=-5)

    assert detector.detect() == before


def test_load_assessment_snapshot():
    sensors = VirtualSensorEngine()
    detector = VirtualLoadDetector(sensors)

    sensors.update(weight_kg=3)
    first = detector.detect()

    sensors.update(weight_kg=12)
    second = detector.detect()

    assert first.weight_kg == 3
    assert first.category == C.LIGHT
    assert second.category == C.OVERLOAD

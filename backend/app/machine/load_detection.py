from dataclasses import dataclass
from enum import StrEnum

from backend.app.machine.sensors import (
    SensorReadings,
    VirtualSensorEngine,
)


MAX_LOAD_KG = 9.0


class LoadCategory(StrEnum):
    EMPTY = "empty"
    LIGHT = "light"
    MEDIUM = "medium"
    HEAVY = "heavy"
    OVERLOAD = "overload"


@dataclass(frozen=True, slots=True)
class LoadAssessment:
    weight_kg: float
    capacity_kg: float
    category: LoadCategory

    @property
    def utilization_percent(self) -> float:
        return round(
            self.weight_kg / self.capacity_kg * 100,
            2,
        )

    @property
    def remaining_capacity_kg(self) -> float:
        return max(
            0.0,
            self.capacity_kg - self.weight_kg,
        )

    @property
    def excess_weight_kg(self) -> float:
        return max(
            0.0,
            self.weight_kg - self.capacity_kg,
        )

    @property
    def load_accepted(self) -> bool:
        return self.category in (
            LoadCategory.LIGHT,
            LoadCategory.MEDIUM,
            LoadCategory.HEAVY,
        )


def assess_load(
    readings: SensorReadings,
) -> LoadAssessment:
    weight = readings.weight_kg

    if weight == 0:
        category = LoadCategory.EMPTY
    elif weight <= 3:
        category = LoadCategory.LIGHT
    elif weight <= 6:
        category = LoadCategory.MEDIUM
    elif weight <= MAX_LOAD_KG:
        category = LoadCategory.HEAVY
    else:
        category = LoadCategory.OVERLOAD

    return LoadAssessment(
        weight_kg=weight,
        capacity_kg=MAX_LOAD_KG,
        category=category,
    )


class VirtualLoadDetector:
    def __init__(self, sensors: VirtualSensorEngine):
        self._sensors = sensors

    def detect(self) -> LoadAssessment:
        return assess_load(self._sensors.read())

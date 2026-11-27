from dataclasses import dataclass, replace


@dataclass(frozen=True, slots=True)
class SensorReadings:
    weight_kg: float = 0.0
    water_temperature_c: float = 25.0
    water_level_percent: float = 0.0
    spin_speed_rpm: int = 0
    turbidity_value: float = 0.0
    door_closed: bool = False
    leakage_detected: bool = False
    door_locked: bool = False

    def __post_init__(self):
        limits = {
            "weight_kg": (0.0, 20.0),
            "water_temperature_c": (0.0, 100.0),
            "water_level_percent": (0.0, 100.0),
            "spin_speed_rpm": (0, 2000),
            "turbidity_value": (0.0, 1.0),
        }

        for name, (minimum, maximum) in limits.items():
            value = getattr(self, name)

            if type(value) not in (int, float):
                raise ValueError(
                    f"{name} must be numeric"
                )

            if not minimum <= value <= maximum:
                raise ValueError(
                    f"{name} must be between "
                    f"{minimum} and {maximum}"
                )

        if type(self.spin_speed_rpm) is not int:
            raise ValueError(
                "spin_speed_rpm must be an integer"
            )

        for name in ("door_closed", "leakage_detected", "door_locked"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(
                    f"{name} must be a boolean"
                )


class VirtualSensorEngine:
    def __init__(self):
        self._readings = SensorReadings()

    def read(self) -> SensorReadings:
        return self._readings

    def update(
        self,
        **changes,
    ) -> SensorReadings:
        updated = replace(
            self._readings,
            **changes,
        )

        self._readings = updated
        return updated

    def reset(self) -> SensorReadings:
        self._readings = SensorReadings()
        return self._readings

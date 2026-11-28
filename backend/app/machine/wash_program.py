"""Validated program parameters for the virtual washing cycle."""

from dataclasses import dataclass

from backend.app.machine.heating import MAX_HEATING_TARGET_C
from backend.app.machine.motor import MAX_MOTOR_SPEED_RPM
from backend.app.machine.water_management import TARGET_LEVELS, validate_custom_fill_target


AMBIENT_TEMPERATURE_C = 25.0
MAX_UNLOCK_TEMPERATURE_C = 45.0
MAX_SPIN_WATER_PERCENT = 5.0
MAX_UNLOCK_WATER_PERCENT = 2.0
MAX_AGITATION_SPEED_RPM = 120
MAX_STAGE_DURATION_SECONDS = 3600
MAX_CYCLE_TIMEOUT_SECONDS = 43200
MAX_RINSE_COUNT = 5


@dataclass(frozen=True, slots=True)
class WashingProgram:
    target_temperature_c: float | None = 40.0
    wash_duration_seconds: int = 120
    wash_speed_rpm: int = 55
    rinse_count: int = 2
    rinse_duration_seconds: int = 40
    rinse_speed_rpm: int = 45
    spin_duration_seconds: int = 60
    spin_speed_rpm: int = 800
    min_agitation_water_percent: float = 20.0
    max_spin_water_percent: float = 0.0
    max_unlock_water_percent: float = 0.0
    max_unlock_temperature_c: float = 40.0
    cycle_timeout_seconds: int = 1800

    def __post_init__(self) -> None:
        integer_limits = (
            ("wash_duration_seconds", 1, MAX_STAGE_DURATION_SECONDS),
            ("rinse_duration_seconds", 1, MAX_STAGE_DURATION_SECONDS),
            ("spin_duration_seconds", 1, MAX_STAGE_DURATION_SECONDS),
            ("wash_speed_rpm", 1, MAX_AGITATION_SPEED_RPM),
            ("rinse_speed_rpm", 1, MAX_AGITATION_SPEED_RPM),
            ("spin_speed_rpm", 1, MAX_MOTOR_SPEED_RPM),
            ("rinse_count", 0, MAX_RINSE_COUNT),
            ("cycle_timeout_seconds", 1, MAX_CYCLE_TIMEOUT_SECONDS),
        )
        for name, minimum, maximum in integer_limits:
            value = getattr(self, name)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{name} must be an integer between {minimum} and {maximum}")

        numeric_limits = (
            ("min_agitation_water_percent", 1.0, min(TARGET_LEVELS.values())),
            ("max_spin_water_percent", 0.0, MAX_SPIN_WATER_PERCENT),
            ("max_unlock_water_percent", 0.0, MAX_UNLOCK_WATER_PERCENT),
            ("max_unlock_temperature_c", AMBIENT_TEMPERATURE_C, MAX_UNLOCK_TEMPERATURE_C),
        )
        for name, minimum, maximum in numeric_limits:
            value = getattr(self, name)
            if type(value) not in (int, float) or not minimum <= value <= maximum:
                raise ValueError(f"{name} must be between {minimum} and {maximum}")

        temperature = self.target_temperature_c
        if temperature is not None and (
            type(temperature) not in (int, float)
            or not 0 < temperature <= MAX_HEATING_TARGET_C
        ):
            raise ValueError(
                f"target_temperature_c must be above 0 and at most {MAX_HEATING_TARGET_C} C"
            )


@dataclass(frozen=True, slots=True)
class CustomWashSnapshot:
    resolved_fill_target_percent: float
    manual_fill_target_percent: float | None = None
    version: int = 1

    def __post_init__(self) -> None:
        if type(self.version) is not int or self.version != 1:
            raise ValueError("Unsupported custom wash snapshot version")
        validate_custom_fill_target(self.resolved_fill_target_percent)
        if self.manual_fill_target_percent is not None:
            validate_custom_fill_target(self.manual_fill_target_percent)
            if self.manual_fill_target_percent != self.resolved_fill_target_percent:
                raise ValueError("Manual and resolved fill targets must agree")

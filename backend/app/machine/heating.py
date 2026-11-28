"""Deterministic heating simulation driven by one-second ticks."""

from enum import StrEnum

from backend.app.machine.sensors import SensorReadings, VirtualSensorEngine
from backend.app.machine.water_management import OVERFLOW_LEVEL


MIN_HEATING_WATER_PERCENT = 20.0
MAX_HEATING_TARGET_C = 90.0
OVERHEAT_C = 95.0
HEATING_RATE_C_PER_SECOND = 2.0
HEATING_TIMEOUT_SECONDS = 60


class HeatingState(StrEnum):
    IDLE = "idle"
    HEATING = "heating"
    TARGET_REACHED = "target_reached"
    FAULT = "fault"


class HeatingFault(StrEnum):
    LEAKAGE = "water_leakage"
    OVERFLOW = "water_overflow"
    DOOR_OPEN = "door_open"
    INSUFFICIENT_WATER = "insufficient_water"
    OVERHEAT = "overheat"
    TIMEOUT = "heating_timeout"


class WaterHeatingEngine:
    def __init__(self, sensors: VirtualSensorEngine):
        self._sensors = sensors
        self._state = HeatingState.IDLE
        self._fault: HeatingFault | None = None
        self._target_temperature_c = 0.0
        self._elapsed_seconds = 0

    @property
    def state(self) -> HeatingState:
        return self._state

    @property
    def fault(self) -> HeatingFault | None:
        return self._fault

    @property
    def target_temperature_c(self) -> float:
        return self._target_temperature_c

    @property
    def elapsed_seconds(self) -> int:
        return self._elapsed_seconds

    @property
    def heater_active(self) -> bool:
        if self._state != HeatingState.HEATING:
            return False

        readings = self._sensors.read()
        return (
            readings.water_temperature_c < self._target_temperature_c
            and self.interlock_fault(readings) is None
        )

    @staticmethod
    def interlock_fault(readings: SensorReadings) -> HeatingFault | None:
        if readings.leakage_detected:
            return HeatingFault.LEAKAGE
        if readings.water_level_percent > OVERFLOW_LEVEL:
            return HeatingFault.OVERFLOW
        if not readings.door_closed:
            return HeatingFault.DOOR_OPEN
        if readings.water_level_percent < MIN_HEATING_WATER_PERCENT:
            return HeatingFault.INSUFFICIENT_WATER
        if readings.water_temperature_c >= OVERHEAT_C:
            return HeatingFault.OVERHEAT
        return None

    def _set_fault(self, fault: HeatingFault) -> HeatingState:
        self._fault = fault
        self._state = HeatingState.FAULT
        return self._state

    def start(self, target_temperature_c: float) -> HeatingState:
        if self._state == HeatingState.FAULT:
            raise RuntimeError("Heating fault must be reset")
        if self._state == HeatingState.HEATING:
            raise RuntimeError("Heating operation already active")
        if (
            type(target_temperature_c) not in (int, float)
            or not 0 < target_temperature_c <= MAX_HEATING_TARGET_C
        ):
            raise ValueError(
                f"Heating target must be above 0 and at most {MAX_HEATING_TARGET_C} C"
            )

        readings = self._sensors.read()
        fault = self.interlock_fault(readings)
        if fault is not None:
            return self._set_fault(fault)

        self._target_temperature_c = float(target_temperature_c)
        self._elapsed_seconds = 0
        if readings.water_temperature_c >= self._target_temperature_c:
            self._state = HeatingState.TARGET_REACHED
        else:
            self._state = HeatingState.HEATING
        return self._state

    def tick(self, *, heat_available: bool = True) -> HeatingState:
        if type(heat_available) is not bool:
            raise ValueError("heat_available must be boolean")
        if self._state != HeatingState.HEATING:
            return self._state

        readings = self._sensors.read()
        fault = self.interlock_fault(readings)
        if fault is not None:
            return self._set_fault(fault)

        self._elapsed_seconds += 1
        temperature = readings.water_temperature_c
        if heat_available and temperature < self._target_temperature_c:
            temperature = min(
                self._target_temperature_c,
                temperature + HEATING_RATE_C_PER_SECOND,
            )
            self._sensors.update(water_temperature_c=temperature)

        if temperature >= self._target_temperature_c:
            self._state = HeatingState.TARGET_REACHED
        elif self._elapsed_seconds >= HEATING_TIMEOUT_SECONDS:
            return self._set_fault(HeatingFault.TIMEOUT)
        return self._state

    def stop(self) -> HeatingState:
        if self._state == HeatingState.FAULT:
            return self._state
        if self._state == HeatingState.HEATING:
            fault = self.interlock_fault(self._sensors.read())
            if fault is not None:
                return self._set_fault(fault)

        self._state = HeatingState.IDLE
        return self._state

    def reset(self) -> HeatingState:
        if self._state == HeatingState.HEATING:
            raise RuntimeError("Stop heating first")
        if (
            self._state == HeatingState.FAULT
            and self.interlock_fault(self._sensors.read()) is not None
        ):
            raise RuntimeError("Unsafe heating sensor condition")
        self._state = HeatingState.IDLE
        self._fault = None
        self._target_temperature_c = 0.0
        self._elapsed_seconds = 0
        return self._state

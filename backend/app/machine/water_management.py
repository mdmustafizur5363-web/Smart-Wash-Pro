from enum import StrEnum

from backend.app.machine.sensors import SensorReadings, VirtualSensorEngine
from backend.app.machine.load_detection import (
    LoadAssessment,
    LoadCategory,
    assess_load,
)


FILL_RATE = 5.0
DRAIN_RATE = 10.0
OVERFLOW_LEVEL = 80.0
FILL_TIMEOUT = 30
DRAIN_TIMEOUT = 20


class WaterState(StrEnum):
    IDLE = "idle"
    FILLING = "filling"
    FILLED = "filled"
    DRAINING = "draining"
    DRAINED = "drained"
    FAULT = "fault"


class WaterFault(StrEnum):
    OVERFLOW = "water_overflow"
    LEAKAGE = "water_leakage"
    DOOR_OPEN = "door_open"
    FILL_TIMEOUT = "fill_timeout"
    DRAIN_TIMEOUT = "drain_timeout"


TARGET_LEVELS = {
    LoadCategory.LIGHT: 35.0,
    LoadCategory.MEDIUM: 50.0,
    LoadCategory.HEAVY: 65.0,
}


# Custom simulation targets stay within the existing maximum preset fill.
MIN_CUSTOM_FILL_PERCENT = 20.0
MAX_CUSTOM_FILL_PERCENT = max(TARGET_LEVELS.values())


def validate_custom_fill_target(target_percent: float) -> float:
    if type(target_percent) not in (int, float) or not MIN_CUSTOM_FILL_PERCENT <= target_percent <= MAX_CUSTOM_FILL_PERCENT:
        raise ValueError(f"Manual fill target must be between {MIN_CUSTOM_FILL_PERCENT:g} and {MAX_CUSTOM_FILL_PERCENT:g}%")
    return float(target_percent)


def resolve_fill_target(load: LoadAssessment, target_percent: float | None = None) -> float:
    if not load.load_accepted:
        raise ValueError("Invalid laundry load")
    return TARGET_LEVELS[load.category] if target_percent is None else validate_custom_fill_target(target_percent)


class WaterManagementEngine:
    def __init__(self, sensors: VirtualSensorEngine):
        self._sensors = sensors
        self._state = WaterState.IDLE
        self._fault: WaterFault | None = None
        self._target_level = 0.0
        self._elapsed_seconds = 0

    @property
    def state(self) -> WaterState:
        return self._state

    @property
    def fault(self) -> WaterFault | None:
        return self._fault

    @property
    def target_level(self) -> float:
        return self._target_level

    @property
    def elapsed_seconds(self) -> int:
        return self._elapsed_seconds

    @property
    def inlet_valve_active(self) -> bool:
        if self._state != WaterState.FILLING:
            return False

        readings = self._sensors.read()
        return (
            readings.water_level_percent < self._target_level
            and self._safety_fault(readings) is None
        )

    @property
    def drain_pump_active(self) -> bool:
        if self._state != WaterState.DRAINING:
            return False

        readings = self._sensors.read()
        return (
            readings.water_level_percent > 0
            and self._safety_fault(readings) is None
        )

    @property
    def active(self) -> bool:
        """Whether a fill or drain is awaiting completion or a fault transition."""
        return self._state in (WaterState.FILLING, WaterState.DRAINING)

    def _check_available(self) -> None:
        if self.active:
            raise RuntimeError("Water operation already active")

        if self._state == WaterState.FAULT:
            raise RuntimeError("Water fault must be reset")

    @staticmethod
    def _safety_fault(readings: SensorReadings) -> WaterFault | None:
        if readings.leakage_detected:
            return WaterFault.LEAKAGE

        if readings.water_level_percent > OVERFLOW_LEVEL:
            return WaterFault.OVERFLOW

        if not readings.door_closed:
            return WaterFault.DOOR_OPEN

        return None

    def _set_fault(self, fault: WaterFault) -> WaterState:
        self._fault = fault
        self._state = WaterState.FAULT
        return self._state

    def start_fill(self, *, target_percent: float | None = None) -> WaterState:
        self._check_available()

        readings = self._sensors.read()
        fault = self._safety_fault(readings)
        if fault is not None:
            return self._set_fault(fault)

        self._target_level = resolve_fill_target(assess_load(readings), target_percent)
        self._elapsed_seconds = 0

        if readings.water_level_percent >= self._target_level:
            self._state = WaterState.FILLED
        else:
            self._state = WaterState.FILLING

        return self._state

    def start_drain(self) -> WaterState:
        self._check_available()

        readings = self._sensors.read()
        fault = self._safety_fault(readings)

        if fault is not None:
            return self._set_fault(fault)

        self._target_level = 0.0
        self._elapsed_seconds = 0

        if readings.water_level_percent == 0:
            self._state = WaterState.DRAINED
        else:
            self._state = WaterState.DRAINING

        return self._state

    def tick(self, flow_available: bool = True) -> WaterState:
        if type(flow_available) is not bool:
            raise ValueError("flow_available must be boolean")

        if not self.active:
            return self._state

        readings = self._sensors.read()
        fault = self._safety_fault(readings)
        if fault is not None:
            return self._set_fault(fault)

        self._elapsed_seconds += 1
        level = readings.water_level_percent

        if self._state == WaterState.FILLING:
            if flow_available and level < self._target_level:
                level = min(
                    self._target_level,
                    level + FILL_RATE,
                )
                self._sensors.update(
                    water_level_percent=level
                )

            if level >= self._target_level:
                self._state = WaterState.FILLED

            elif self._elapsed_seconds >= FILL_TIMEOUT:
                self._set_fault(WaterFault.FILL_TIMEOUT)

        elif self._state == WaterState.DRAINING:
            if flow_available and level > 0:
                level = max(0.0, level - DRAIN_RATE)
                self._sensors.update(
                    water_level_percent=level
                )

            if level == 0:
                self._state = WaterState.DRAINED

            elif self._elapsed_seconds >= DRAIN_TIMEOUT:
                self._set_fault(WaterFault.DRAIN_TIMEOUT)

        return self._state

    def stop(self) -> WaterState:
        if self._state == WaterState.FAULT:
            return self._state
        if self.active:
            fault = self._safety_fault(self._sensors.read())
            if fault is not None:
                return self._set_fault(fault)

        self._state = WaterState.IDLE
        return self._state

    def reset(self) -> WaterState:
        if self.active:
            raise RuntimeError("Stop water operation first")

        if (
            self._state == WaterState.FAULT
            and self._safety_fault(self._sensors.read()) is not None
        ):
            raise RuntimeError("Unsafe sensor condition")

        self._state = WaterState.IDLE
        self._fault = None
        self._target_level = 0.0
        self._elapsed_seconds = 0

        return self._state

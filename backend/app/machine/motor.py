"""Deterministic motor simulation driven by one-second ticks."""

from enum import StrEnum

from backend.app.machine.load_detection import MAX_LOAD_KG
from backend.app.machine.sensors import SensorReadings, VirtualSensorEngine


MAX_MOTOR_SPEED_RPM = 1200
ACCELERATION_RPM_PER_SECOND = 100
DECELERATION_RPM_PER_SECOND = 150
COAST_RPM_PER_SECOND = 50
MOTOR_RAMP_TIMEOUT_SECONDS = 20
MOTOR_STOP_TIMEOUT_SECONDS = 20


class MotorState(StrEnum):
    IDLE = "idle"
    RAMPING = "ramping"
    RUNNING = "running"
    STOPPING = "stopping"
    FAULT = "fault"


class MotorFault(StrEnum):
    LEAKAGE = "water_leakage"
    DOOR_OPEN = "door_open"
    DOOR_UNLOCKED = "door_unlocked"
    OVERSPEED = "motor_overspeed"
    OVERLOAD = "motor_overload"
    UNEXPECTED_MOTION = "unexpected_motor_motion"
    RAMP_TIMEOUT = "motor_ramp_timeout"
    STOP_TIMEOUT = "motor_stop_timeout"
    DRIVE_INHIBITED = "motor_drive_inhibited"


class MotorSimulationEngine:
    def __init__(self, sensors: VirtualSensorEngine):
        self._sensors = sensors
        self._state = MotorState.IDLE
        self._fault: MotorFault | None = None
        self._target_speed_rpm = 0
        self._elapsed_seconds = 0

    @property
    def state(self) -> MotorState:
        return self._state

    @property
    def fault(self) -> MotorFault | None:
        return self._fault

    @property
    def target_speed_rpm(self) -> int:
        return self._target_speed_rpm

    @property
    def elapsed_seconds(self) -> int:
        return self._elapsed_seconds

    @property
    def drive_enabled(self) -> bool:
        if not self._operation_in_progress:
            return False

        readings = self._sensors.read()
        if self._state == MotorState.STOPPING and readings.spin_speed_rpm == 0:
            return False
        return self._safety_fault(readings) is None

    @property
    def _operation_in_progress(self) -> bool:
        return self._state in (MotorState.RAMPING, MotorState.RUNNING, MotorState.STOPPING)

    @staticmethod
    def _safety_fault(readings: SensorReadings) -> MotorFault | None:
        if readings.leakage_detected:
            return MotorFault.LEAKAGE
        if not readings.door_closed:
            return MotorFault.DOOR_OPEN
        if not readings.door_locked:
            return MotorFault.DOOR_UNLOCKED
        if readings.spin_speed_rpm > MAX_MOTOR_SPEED_RPM:
            return MotorFault.OVERSPEED
        if readings.weight_kg > MAX_LOAD_KG:
            return MotorFault.OVERLOAD
        return None

    def _set_fault(self, fault: MotorFault) -> MotorState:
        self._fault = fault
        self._target_speed_rpm = 0
        self._state = MotorState.FAULT
        return self._state

    def start(self, target_speed_rpm: int, *, ramp_elapsed_seconds: int = 0) -> MotorState:
        if self._state == MotorState.FAULT:
            raise RuntimeError("Motor fault must be reset")
        if self._operation_in_progress:
            raise RuntimeError("Motor operation already active")
        if (
            type(target_speed_rpm) is not int
            or not 0 < target_speed_rpm <= MAX_MOTOR_SPEED_RPM
        ):
            raise ValueError(
                f"Motor target must be an integer from 1 to {MAX_MOTOR_SPEED_RPM} RPM"
            )

        if (
            type(ramp_elapsed_seconds) is not int
            or not 0 <= ramp_elapsed_seconds < MOTOR_RAMP_TIMEOUT_SECONDS
        ):
            raise ValueError("ramp_elapsed_seconds must be within the motor ramp budget")

        readings = self._sensors.read()
        fault = self._safety_fault(readings)
        if fault is not None:
            return self._set_fault(fault)
        if readings.spin_speed_rpm != 0:
            return self._set_fault(MotorFault.UNEXPECTED_MOTION)

        self._target_speed_rpm = target_speed_rpm
        self._elapsed_seconds = ramp_elapsed_seconds
        self._state = MotorState.RAMPING
        return self._state

    def tick(self, *, speed_change_available: bool = True) -> MotorState:
        if type(speed_change_available) is not bool:
            raise ValueError("speed_change_available must be boolean")
        readings = self._sensors.read()
        speed = readings.spin_speed_rpm
        if self._state == MotorState.IDLE:
            if speed != 0:
                fault = self._safety_fault(readings) or MotorFault.UNEXPECTED_MOTION
                return self._set_fault(fault)
            return self._state

        if self._state == MotorState.FAULT:
            if speed > 0:
                self._sensors.update(spin_speed_rpm=max(0, speed - COAST_RPM_PER_SECOND))
            return self._state

        fault = self._safety_fault(readings)
        if fault is not None:
            return self._set_fault(fault)

        if self._state == MotorState.RUNNING:
            if speed == self._target_speed_rpm:
                return self._state
            self._state = MotorState.RAMPING
            self._elapsed_seconds = 0

        self._elapsed_seconds += 1
        if speed_change_available and speed != self._target_speed_rpm:
            if speed < self._target_speed_rpm:
                speed = min(self._target_speed_rpm, speed + ACCELERATION_RPM_PER_SECOND)
            else:
                speed = max(self._target_speed_rpm, speed - DECELERATION_RPM_PER_SECOND)
            self._sensors.update(spin_speed_rpm=speed)

        if self._state == MotorState.STOPPING:
            if speed == 0:
                self._state = MotorState.IDLE
            elif self._elapsed_seconds >= MOTOR_STOP_TIMEOUT_SECONDS:
                return self._set_fault(MotorFault.STOP_TIMEOUT)
        elif speed == self._target_speed_rpm:
            self._state = MotorState.RUNNING
        elif self._elapsed_seconds >= MOTOR_RAMP_TIMEOUT_SECONDS:
            return self._set_fault(MotorFault.RAMP_TIMEOUT)
        return self._state

    def stop(self) -> MotorState:
        if not self._operation_in_progress:
            return self._state

        readings = self._sensors.read()
        fault = self._safety_fault(readings)
        if fault is not None:
            return self._set_fault(fault)
        if self._state == MotorState.STOPPING:
            return self._state

        self._target_speed_rpm = 0
        self._elapsed_seconds = 0
        if readings.spin_speed_rpm == 0:
            self._state = MotorState.IDLE
        else:
            self._state = MotorState.STOPPING
        return self._state

    def inhibit_drive(self) -> MotorState:
        """Disable drive immediately and let any residual simulated speed coast."""
        if self._state == MotorState.FAULT:
            return self._state

        readings = self._sensors.read()
        if self._state == MotorState.IDLE and readings.spin_speed_rpm == 0:
            return self._state
        return self._set_fault(self._safety_fault(readings) or MotorFault.DRIVE_INHIBITED)

    def reset(self) -> MotorState:
        if self._operation_in_progress:
            raise RuntimeError("Stop the motor first")

        readings = self._sensors.read()
        if readings.spin_speed_rpm != 0:
            raise RuntimeError("Motor must be stationary")
        if self._state == MotorState.FAULT and self._safety_fault(readings) is not None:
            raise RuntimeError("Unsafe motor sensor condition")

        self._state = MotorState.IDLE
        self._fault = None
        self._target_speed_rpm = 0
        self._elapsed_seconds = 0
        return self._state

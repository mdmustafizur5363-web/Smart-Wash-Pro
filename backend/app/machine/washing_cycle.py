"""Orchestrate one virtual washing cycle with explicit one-second ticks."""

from dataclasses import dataclass
from enum import StrEnum

from backend.app.machine.heating import OVERHEAT_C, HeatingFault, HeatingState, WaterHeatingEngine
from backend.app.machine.load_detection import MAX_LOAD_KG, assess_load
from backend.app.machine.motor import (
    MOTOR_RAMP_TIMEOUT_SECONDS,
    MotorFault,
    MotorSimulationEngine,
    MotorState,
)
from backend.app.machine.sensors import SensorReadings, VirtualSensorEngine
from backend.app.machine.state_machine import WashingMachineStateMachine
from backend.app.machine.states import MachineEvent, MachineState
from backend.app.machine.wash_program import AMBIENT_TEMPERATURE_C, WashingProgram
from backend.app.machine.water_management import (
    OVERFLOW_LEVEL,
    WaterFault,
    WaterManagementEngine,
    WaterState,
)


COOLING_RATE_C_PER_SECOND = 2.0


class CycleStage(StrEnum):
    IDLE = "idle"
    WASH_FILL = "wash_fill"
    WASH_HEAT = "wash_heat"
    WASH_AGITATE = "wash_agitate"
    WASH_STOP = "wash_stop"
    WASH_DRAIN = "wash_drain"
    RINSE_FILL = "rinse_fill"
    RINSE_AGITATE = "rinse_agitate"
    RINSE_STOP = "rinse_stop"
    RINSE_DRAIN = "rinse_drain"
    SPIN = "spin"
    SPIN_STOP = "spin_stop"
    COOL_DOWN = "cool_down"
    COMPLETE = "complete"


class CycleFaultCode(StrEnum):
    DOOR_OPEN = "door_open"
    DOOR_UNLOCKED = "door_unlocked"
    LEAKAGE = "water_leakage"
    OVERFLOW = "water_overflow"
    OVERHEAT = "overheat"
    INVALID_LOAD = "invalid_load"
    AGITATION_WATER_LOW = "agitation_water_low"
    SPIN_WATER_HIGH = "spin_water_high"
    COMPLETION_WATER_HIGH = "completion_water_high"
    INCOMPATIBLE_ACTUATORS = "incompatible_actuators"
    MOTOR_STAGE_TIMEOUT = "motor_stage_timeout"
    TIMEOUT = "cycle_timeout"


class FaultSource(StrEnum):
    CYCLE = "cycle"
    WATER = "water"
    HEATER = "heater"
    MOTOR = "motor"


@dataclass(frozen=True, slots=True)
class CycleFault:
    source: FaultSource
    code: CycleFaultCode | WaterFault | HeatingFault | MotorFault
    stage: CycleStage
    elapsed_seconds: int


@dataclass(frozen=True, slots=True)
class CycleOutputs:
    inlet_valve_active: bool = False
    drain_pump_active: bool = False
    heater_active: bool = False
    motor_drive_enabled: bool = False


@dataclass(frozen=True, slots=True)
class CycleStatus:
    state: MachineState
    stage: CycleStage
    elapsed_seconds: int
    stage_elapsed_seconds: int
    rinses_completed: int
    water_target_percent: float
    readings: SensorReadings
    outputs: CycleOutputs
    fault: CycleFault | None


_FILL_STAGES = (CycleStage.WASH_FILL, CycleStage.RINSE_FILL)
_DRAIN_STAGES = (CycleStage.WASH_DRAIN, CycleStage.RINSE_DRAIN)
_AGITATION_STAGES = (
    CycleStage.WASH_AGITATE, CycleStage.WASH_STOP,
    CycleStage.RINSE_AGITATE, CycleStage.RINSE_STOP,
)
_STOP_FOR_STAGE = {
    CycleStage.WASH_AGITATE: CycleStage.WASH_STOP,
    CycleStage.RINSE_AGITATE: CycleStage.RINSE_STOP,
    CycleStage.SPIN: CycleStage.SPIN_STOP,
}
_AFTER_STOP = {
    CycleStage.WASH_STOP: CycleStage.WASH_DRAIN,
    CycleStage.RINSE_STOP: CycleStage.RINSE_DRAIN,
    CycleStage.SPIN_STOP: CycleStage.COOL_DOWN,
}
_MOTOR_STAGES = frozenset(_STOP_FOR_STAGE) | frozenset(_AFTER_STOP)


class WashingCycleEngine:
    """Own the water, heater and motor engines for one shared virtual sensor."""

    def __init__(self, sensors: VirtualSensorEngine):
        self._sensors = sensors
        self._machine = WashingMachineStateMachine()
        self._clear_cycle()

    def _clear_cycle(self) -> None:
        self._water = WaterManagementEngine(self._sensors)
        self._heater = WaterHeatingEngine(self._sensors)
        self._motor = MotorSimulationEngine(self._sensors)
        self._program = WashingProgram()
        self._stage = CycleStage.IDLE
        self._fault: CycleFault | None = None
        self._elapsed_seconds = 0
        self._stage_started_at = 0
        self._rinses_completed = 0
        self._seconds_at_speed = 0

    @property
    def _active(self) -> bool:
        return self._machine.state in (MachineState.PREPARING, MachineState.RUNNING)

    @property
    def status(self) -> CycleStatus:
        readings = self._sensors.read()
        outputs = CycleOutputs()
        if self._active and self._interlock_fault(readings) is None:
            if self._stage in _FILL_STAGES and not readings.spin_speed_rpm:
                outputs = CycleOutputs(inlet_valve_active=self._water.inlet_valve_active)
            elif self._stage in _DRAIN_STAGES and not readings.spin_speed_rpm:
                outputs = CycleOutputs(drain_pump_active=self._water.drain_pump_active)
            elif self._stage == CycleStage.WASH_HEAT and not readings.spin_speed_rpm:
                outputs = CycleOutputs(heater_active=self._heater.heater_active)
            elif self._stage in _MOTOR_STAGES:
                outputs = CycleOutputs(motor_drive_enabled=self._motor.drive_enabled)

        return CycleStatus(
            state=self._machine.state,
            stage=self._stage,
            elapsed_seconds=self._elapsed_seconds,
            stage_elapsed_seconds=self._elapsed_seconds - self._stage_started_at,
            rinses_completed=self._rinses_completed,
            water_target_percent=self._water.target_level,
            readings=readings,
            outputs=outputs,
            fault=self._fault,
        )

    def start(self, program: WashingProgram) -> CycleStatus:
        if self._machine.state != MachineState.IDLE:
            raise RuntimeError("Reset the cycle before starting a new program")
        if type(program) is not WashingProgram:
            raise TypeError("program must be a WashingProgram")

        readings = self._sensors.read()
        if not assess_load(readings).load_accepted:
            raise ValueError("Laundry load must be nonempty and within capacity")
        if not readings.door_closed or not readings.door_locked:
            raise ValueError("Door closure and independent lock confirmation are required")

        self._program = program
        self._machine.dispatch(MachineEvent.START)
        if self._check_interlocks(readings):
            self._motor.tick()
            if not self._propagate_child_fault():
                self._enter(CycleStage.WASH_FILL)
        return self.status

    def tick(
        self,
        *,
        flow_available: bool = True,
        heat_available: bool = True,
        speed_change_available: bool = True,
    ) -> CycleStatus:
        for name, available in (
            ("flow_available", flow_available),
            ("heat_available", heat_available),
            ("speed_change_available", speed_change_available),
        ):
            if type(available) is not bool:
                raise ValueError(f"{name} must be boolean")

        if self._machine.state == MachineState.FAULT:
            self._motor.tick()
            return self.status
        if self._machine.state == MachineState.IDLE:
            self._motor.tick()
            self._propagate_child_fault()
            return self.status
        if not self._active:
            return self.status

        self._elapsed_seconds += 1
        readings = self._sensors.read()
        if not self._check_interlocks(readings):
            return self.status
        if self._stage not in _MOTOR_STAGES:
            self._motor.tick()
            if self._propagate_child_fault():
                return self.status

        if self._stage in _FILL_STAGES:
            self._tick_fill(flow_available)
        elif self._stage in _DRAIN_STAGES:
            self._tick_drain(flow_available)
        elif self._stage == CycleStage.WASH_HEAT:
            self._tick_heat(heat_available)
        elif self._stage in _STOP_FOR_STAGE:
            self._tick_motor_run(readings, speed_change_available)
        elif self._stage in _AFTER_STOP:
            if self._motor.tick(speed_change_available=speed_change_available) == MotorState.IDLE:
                self._enter(_AFTER_STOP[self._stage])
        elif self._stage == CycleStage.COOL_DOWN:
            self._tick_cool_down(readings)

        if self._active and not self._propagate_child_fault():
            if self._elapsed_seconds >= self._program.cycle_timeout_seconds:
                self._trip(FaultSource.CYCLE, CycleFaultCode.TIMEOUT)
        return self.status

    def reset(self) -> CycleStatus:
        if self._machine.state not in (MachineState.FAULT, MachineState.COMPLETED):
            raise RuntimeError("Only a faulted or completed cycle may be reset")
        readings = self._sensors.read()
        if not self._safe_for_release(readings):
            raise RuntimeError(
                "Reset requires a stationary, cool drum, safe water level and no leak"
            )
        if self._fault is not None and readings.weight_kg > MAX_LOAD_KG:
            raise RuntimeError("Reset requires clearing the simulated overload")

        self._sensors.update(door_locked=False)
        self._machine.dispatch(MachineEvent.RESET)
        self._clear_cycle()
        return self.status

    def _enter(self, stage: CycleStage) -> None:
        if self._elapsed_seconds >= self._program.cycle_timeout_seconds:
            self._trip(FaultSource.CYCLE, CycleFaultCode.TIMEOUT)
            return

        self._set_stage(stage)
        if not self._check_interlocks(self._sensors.read()):
            return
        if (
            self._water.active
            or self._heater.state == HeatingState.HEATING
            or (stage not in _AFTER_STOP and self._motor.state != MotorState.IDLE)
        ):
            self._trip(FaultSource.CYCLE, CycleFaultCode.INCOMPATIBLE_ACTUATORS)
            return

        if stage in _FILL_STAGES:
            self._water.start_fill()
        elif stage in _DRAIN_STAGES:
            self._water.start_drain()
        elif stage == CycleStage.WASH_HEAT:
            temperature = self._program.target_temperature_c
            assert temperature is not None
            self._heater.start(temperature)
        elif stage in _STOP_FOR_STAGE:
            speed, _ = self._motor_settings()
            self._motor.start(speed)
        elif stage in _AFTER_STOP:
            self._motor.stop()
        self._propagate_child_fault()

    def _set_stage(self, stage: CycleStage) -> None:
        self._stage = stage
        self._stage_started_at = self._elapsed_seconds
        self._seconds_at_speed = 0

    def _tick_fill(self, flow_available: bool) -> None:
        if (
            self._water.state == WaterState.FILLED
            and self._sensors.read().water_level_percent < self._water.target_level
        ):
            self._water.start_fill()
        if self._water.tick(flow_available) != WaterState.FILLED:
            return

        if self._stage == CycleStage.WASH_FILL:
            self._machine.dispatch(MachineEvent.READY)
            next_stage = (
                CycleStage.WASH_AGITATE if self._program.target_temperature_c is None
                else CycleStage.WASH_HEAT
            )
        else:
            next_stage = CycleStage.RINSE_AGITATE
        self._enter(next_stage)

    def _tick_heat(self, heat_available: bool) -> None:
        target = self._heater.target_temperature_c
        if (
            self._heater.state == HeatingState.TARGET_REACHED
            and self._sensors.read().water_temperature_c < target
        ):
            self._heater.start(target)
        if self._heater.tick(heat_available=heat_available) == HeatingState.TARGET_REACHED:
            self._enter(CycleStage.WASH_AGITATE)

    def _tick_drain(self, flow_available: bool) -> None:
        if self._water.tick(flow_available) != WaterState.DRAINED:
            return

        if self._stage == CycleStage.RINSE_DRAIN:
            self._rinses_completed += 1
        next_stage = (
            CycleStage.RINSE_FILL if self._rinses_completed < self._program.rinse_count
            else CycleStage.SPIN
        )
        self._enter(next_stage)

    def _motor_settings(self) -> tuple[int, int]:
        if self._stage == CycleStage.WASH_AGITATE:
            return self._program.wash_speed_rpm, self._program.wash_duration_seconds
        if self._stage == CycleStage.RINSE_AGITATE:
            return self._program.rinse_speed_rpm, self._program.rinse_duration_seconds
        return self._program.spin_speed_rpm, self._program.spin_duration_seconds

    def _tick_motor_run(self, readings: SensorReadings, speed_change_available: bool) -> None:
        speed, duration = self._motor_settings()
        already_at_speed = (
            self._motor.state == MotorState.RUNNING and readings.spin_speed_rpm == speed
        )
        state = self._motor.tick(speed_change_available=speed_change_available)
        if state == MotorState.FAULT:
            return
        if already_at_speed and state == MotorState.RUNNING:
            self._seconds_at_speed += 1
            if self._seconds_at_speed >= duration:
                self._enter(_STOP_FOR_STAGE[self._stage])
                return

        stage_seconds = self._elapsed_seconds - self._stage_started_at
        if stage_seconds >= duration + MOTOR_RAMP_TIMEOUT_SECONDS:
            self._trip(FaultSource.CYCLE, CycleFaultCode.MOTOR_STAGE_TIMEOUT)

    def _tick_cool_down(self, readings: SensorReadings) -> None:
        if readings.water_temperature_c > self._program.max_unlock_temperature_c:
            readings = self._sensors.update(
                water_temperature_c=max(
                    AMBIENT_TEMPERATURE_C,
                    readings.water_temperature_c - COOLING_RATE_C_PER_SECOND,
                )
            )
        if self._safe_for_release(readings):
            self._sensors.update(door_locked=False)
            self._machine.dispatch(MachineEvent.COMPLETE)
            self._set_stage(CycleStage.COMPLETE)

    def _safe_for_release(self, readings: SensorReadings) -> bool:
        return (
            readings.spin_speed_rpm == 0
            and readings.water_level_percent <= self._program.max_unlock_water_percent
            and readings.water_temperature_c <= self._program.max_unlock_temperature_c
            and not readings.leakage_detected
        )

    def _interlock_fault(self, readings: SensorReadings) -> CycleFaultCode | None:
        if not readings.door_closed:
            return CycleFaultCode.DOOR_OPEN
        if not readings.door_locked:
            return CycleFaultCode.DOOR_UNLOCKED
        if readings.leakage_detected:
            return CycleFaultCode.LEAKAGE
        if readings.water_level_percent > OVERFLOW_LEVEL:
            return CycleFaultCode.OVERFLOW
        if readings.water_temperature_c >= OVERHEAT_C:
            return CycleFaultCode.OVERHEAT
        if not assess_load(readings).load_accepted:
            return CycleFaultCode.INVALID_LOAD
        if (
            self._stage in _AGITATION_STAGES
            and readings.water_level_percent < self._program.min_agitation_water_percent
        ):
            return CycleFaultCode.AGITATION_WATER_LOW
        if (
            self._stage in (CycleStage.SPIN, CycleStage.SPIN_STOP)
            and readings.water_level_percent > self._program.max_spin_water_percent
        ):
            return CycleFaultCode.SPIN_WATER_HIGH
        if (
            self._stage == CycleStage.COOL_DOWN
            and readings.water_level_percent > self._program.max_unlock_water_percent
        ):
            return CycleFaultCode.COMPLETION_WATER_HIGH
        return None

    def _check_interlocks(self, readings: SensorReadings) -> bool:
        fault = self._interlock_fault(readings)
        if fault is not None:
            self._trip(FaultSource.CYCLE, fault)
            return False
        return True

    def _propagate_child_fault(self) -> bool:
        for source, fault in (
            (FaultSource.WATER, self._water.fault),
            (FaultSource.HEATER, self._heater.fault),
            (FaultSource.MOTOR, self._motor.fault),
        ):
            if fault is not None:
                self._trip(source, fault)
                return True
        return False

    def _trip(
        self,
        source: FaultSource,
        code: CycleFaultCode | WaterFault | HeatingFault | MotorFault,
    ) -> None:
        self._fault = CycleFault(source, code, self._stage, self._elapsed_seconds)
        self._machine.dispatch(MachineEvent.FAULT)
        self._water.stop()
        self._heater.stop()
        self._motor.inhibit_drive()

"""Orchestrate one virtual washing cycle with explicit one-second ticks."""

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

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


if TYPE_CHECKING:
    from backend.app.machine.cycle_progress import CycleProgress


COOLING_RATE_C_PER_SECOND = 2.0
CANCEL_SHUTDOWN_TIMEOUT_SECONDS = 60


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


class CycleCommand(StrEnum):
    START = "start"
    PAUSE = "pause"
    RESUME = "resume"
    CANCEL = "cancel"
    RESET = "reset"


class ControlPhase(StrEnum):
    NONE = "none"
    PAUSING = "pausing"
    CANCELLING_STOP = "cancelling_stop"
    CANCELLING_DRAIN = "cancelling_drain"
    CANCELLING_COOL = "cancelling_cool"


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
    CANCEL_TIMEOUT = "cancel_timeout"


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
    simulated_elapsed_seconds: int
    control_phase: ControlPhase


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
    current_rinse_number: int | None
    water_target_percent: float
    readings: SensorReadings
    outputs: CycleOutputs
    fault: CycleFault | None
    control_phase: ControlPhase
    allowed_commands: tuple[CycleCommand, ...]
    paused_seconds: int
    shutdown_seconds: int
    simulated_elapsed_seconds: int
    remaining_cycle_seconds: int | None


_RINSE_STAGES = (
    CycleStage.RINSE_FILL,
    CycleStage.RINSE_AGITATE,
    CycleStage.RINSE_STOP,
    CycleStage.RINSE_DRAIN,
)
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


def _motor_target(stage: CycleStage, program: WashingProgram) -> tuple[int, int]:
    if stage == CycleStage.WASH_AGITATE:
        return program.wash_speed_rpm, program.wash_duration_seconds
    if stage == CycleStage.RINSE_AGITATE:
        return program.rinse_speed_rpm, program.rinse_duration_seconds
    return program.spin_speed_rpm, program.spin_duration_seconds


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
        self._current_rinse_number: int | None = None
        self._seconds_at_speed = 0
        self._control_phase = ControlPhase.NONE
        self._paused_seconds = 0
        self._shutdown_seconds = 0
        self._shutdown_started_at = 0
        self._interrupted_ramp_seconds = 0
        self._frozen_progress: CycleProgress | None = None
        self._progress_availability = (True, True, True)

    @property
    def _active(self) -> bool:
        return self._machine.state in (MachineState.PREPARING, MachineState.RUNNING)

    @property
    def _simulated_elapsed_seconds(self) -> int:
        return self._elapsed_seconds + self._paused_seconds + self._shutdown_seconds

    def _allowed_commands(self) -> tuple[CycleCommand, ...]:
        if self._control_phase == ControlPhase.PAUSING:
            return (CycleCommand.CANCEL,)
        if self._control_phase != ControlPhase.NONE:
            return ()

        state = self._machine.state
        if state == MachineState.IDLE:
            return (CycleCommand.START,)
        if self._active:
            return (CycleCommand.PAUSE, CycleCommand.CANCEL)
        if state == MachineState.PAUSED:
            return (CycleCommand.RESUME, CycleCommand.CANCEL)
        return (CycleCommand.RESET,)

    def _require_command(self, command: CycleCommand) -> None:
        if command not in self._allowed_commands():
            raise RuntimeError(f"Cannot {command} cycle in its current state")

    @property
    def status(self) -> CycleStatus:
        readings = self._sensors.read()
        remaining = None
        if self._active or self._machine.state == MachineState.PAUSED:
            remaining = self._program.cycle_timeout_seconds - self._elapsed_seconds
        return CycleStatus(
            state=self._machine.state,
            stage=self._stage,
            elapsed_seconds=self._elapsed_seconds,
            stage_elapsed_seconds=self._elapsed_seconds - self._stage_started_at,
            rinses_completed=self._rinses_completed,
            current_rinse_number=self._current_rinse_number,
            water_target_percent=self._water.target_level,
            readings=readings,
            outputs=self._outputs(readings),
            fault=self._fault,
            control_phase=self._control_phase,
            allowed_commands=self._allowed_commands(),
            paused_seconds=self._paused_seconds,
            shutdown_seconds=self._shutdown_seconds,
            simulated_elapsed_seconds=self._simulated_elapsed_seconds,
            remaining_cycle_seconds=remaining,
        )

    @property
    def progress(self) -> "CycleProgress":
        """Return a read-only forecast from the current serialized controller state."""
        from backend.app.machine.cycle_progress import EstimateInputs, estimate_progress

        status = self.status
        flow, heat, speed_change = self._progress_availability
        return estimate_progress(
            EstimateInputs(
                status=status,
                program=self._program,
                water_state=self._water.state,
                water_elapsed=self._water.elapsed_seconds,
                heater_state=self._heater.state,
                heater_elapsed=self._heater.elapsed_seconds,
                motor_state=self._motor.state,
                motor_elapsed=self._motor.elapsed_seconds,
                dwell_elapsed=self._seconds_at_speed,
                shutdown_elapsed=self._shutdown_seconds - self._shutdown_started_at,
                flow_available=flow,
                heat_available=heat,
                speed_change_available=speed_change,
                safe_to_estimate=self._progress_interlocks_clear(status),
            ),
            self._frozen_progress,
        )

    def _progress_interlocks_clear(self, status: CycleStatus) -> bool:
        phase = status.control_phase
        readings = status.readings
        check_stage = phase in (ControlPhase.NONE, ControlPhase.PAUSING) or (
            phase == ControlPhase.CANCELLING_STOP and self._motor.state != MotorState.IDLE
        )
        if self._interlock_fault(readings, check_stage=check_stage) is not None:
            return False
        if readings.spin_speed_rpm and not self._motor.drive_enabled:
            return False
        if (
            phase in (ControlPhase.NONE, ControlPhase.PAUSING)
            and status.stage == CycleStage.WASH_HEAT
            and (
                self._heater.state == HeatingState.HEATING
                or readings.water_temperature_c < self._heater.target_temperature_c
            )
        ):
            return self._heater.interlock_fault(readings) is None
        return True

    def _outputs(self, readings: SensorReadings) -> CycleOutputs:
        phase = self._control_phase
        if phase in (ControlPhase.PAUSING, ControlPhase.CANCELLING_STOP):
            if self._interlock_fault(readings) is None:
                return CycleOutputs(motor_drive_enabled=self._motor.drive_enabled)
            return CycleOutputs()
        if phase == ControlPhase.CANCELLING_DRAIN:
            if (
                not readings.spin_speed_rpm
                and self._interlock_fault(readings, check_stage=False) is None
            ):
                return CycleOutputs(drain_pump_active=self._water.drain_pump_active)
            return CycleOutputs()
        if phase != ControlPhase.NONE or not self._active or self._interlock_fault(readings):
            return CycleOutputs()

        if self._stage in _MOTOR_STAGES:
            return CycleOutputs(motor_drive_enabled=self._motor.drive_enabled)
        if readings.spin_speed_rpm:
            return CycleOutputs()
        if self._stage in _FILL_STAGES:
            return CycleOutputs(inlet_valve_active=self._water.inlet_valve_active)
        if self._stage in _DRAIN_STAGES:
            return CycleOutputs(drain_pump_active=self._water.drain_pump_active)
        if self._stage == CycleStage.WASH_HEAT:
            return CycleOutputs(heater_active=self._heater.heater_active)
        return CycleOutputs()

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

    def pause(self) -> CycleStatus:
        self._require_command(CycleCommand.PAUSE)
        if not self._check_control_safety():
            return self.status

        self._frozen_progress = self.progress
        self._shutdown_started_at = self._shutdown_seconds
        self._interrupted_ramp_seconds = 0
        if self._motor.state == MotorState.RAMPING:
            self._interrupted_ramp_seconds = self._motor.elapsed_seconds
        self._control_phase = ControlPhase.PAUSING
        self._motor.stop()
        self._propagate_child_fault()
        return self.status

    def resume(self) -> CycleStatus:
        self._require_command(CycleCommand.RESUME)
        if not self._check_control_safety():
            return self.status

        if self._stage in _FILL_STAGES:
            self._rearm_fill_if_needed()
        elif self._stage == CycleStage.WASH_HEAT:
            self._rearm_heat_if_needed()
        if self._propagate_child_fault():
            return self.status

        event = MachineEvent.RESUME
        if self._stage == CycleStage.WASH_FILL:
            event = MachineEvent.RESUME_PREPARATION
        self._machine.dispatch(event)
        self._frozen_progress = None
        if self._stage in _STOP_FOR_STAGE:
            speed, _ = _motor_target(self._stage, self._program)
            self._motor.start(speed, ramp_elapsed_seconds=self._interrupted_ramp_seconds)
            self._propagate_child_fault()
        return self.status

    def cancel(self) -> CycleStatus:
        self._require_command(CycleCommand.CANCEL)
        if not self._check_control_safety():
            return self.status

        if self._frozen_progress is None:
            self._frozen_progress = self.progress
        self._shutdown_started_at = self._shutdown_seconds
        self._control_phase = ControlPhase.CANCELLING_STOP
        if self._water.state != WaterState.DRAINING:
            self._water.stop()
        self._heater.stop()
        self._motor.stop()
        self._propagate_child_fault()
        return self.status

    def _check_control_safety(self) -> bool:
        readings = self._sensors.read()
        if not self._check_interlocks(readings) or not self._check_interrupted_heat(readings):
            return False
        if self._motor.state == MotorState.IDLE:
            self._motor.tick()
        return not self._propagate_child_fault()

    def _check_interrupted_heat(self, readings: SensorReadings) -> bool:
        if self._stage == CycleStage.WASH_HEAT and (
            self._heater.state == HeatingState.HEATING
            or readings.water_temperature_c < self._heater.target_temperature_c
        ):
            fault = self._heater.interlock_fault(readings)
            if fault is not None:
                self._trip(FaultSource.HEATER, fault)
                return False
        return True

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

        if self._active or self._machine.state == MachineState.PAUSED:
            self._progress_availability = (flow_available, heat_available, speed_change_available)

        if self._machine.state == MachineState.FAULT:
            self._motor.tick()
            return self.status
        if self._machine.state == MachineState.IDLE:
            self._motor.tick()
            self._propagate_child_fault()
            return self.status
        if self._control_phase != ControlPhase.NONE:
            self._shutdown_seconds += 1
            if self._control_phase == ControlPhase.PAUSING:
                self._tick_pause(speed_change_available)
            else:
                self._tick_cancel(flow_available, speed_change_available)
            return self.status
        if self._machine.state == MachineState.PAUSED:
            self._paused_seconds += 1
            self._check_control_safety()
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

    def _tick_pause(self, speed_change_available: bool) -> None:
        readings = self._sensors.read()
        if not self._check_interlocks(readings) or not self._check_interrupted_heat(readings):
            return
        state = self._motor.tick(speed_change_available=speed_change_available)
        if self._propagate_child_fault() or state != MotorState.IDLE:
            return

        event = MachineEvent.PAUSE
        if self._machine.state == MachineState.PREPARING:
            event = MachineEvent.PAUSE_PREPARATION
        self._machine.dispatch(event)
        self._control_phase = ControlPhase.NONE

    def _tick_cancel(self, flow_available: bool, speed_change_available: bool) -> None:
        phase = self._control_phase
        readings = self._sensors.read()
        braking = phase == ControlPhase.CANCELLING_STOP and self._motor.state != MotorState.IDLE
        if not self._check_interlocks(readings, check_stage=braking):
            return
        state = self._motor.tick(speed_change_available=speed_change_available)
        if self._propagate_child_fault():
            return

        next_phase = None
        if phase == ControlPhase.CANCELLING_STOP:
            if state == MotorState.IDLE:
                next_phase = ControlPhase.CANCELLING_DRAIN
        elif phase == ControlPhase.CANCELLING_DRAIN:
            if self._water.state == WaterState.DRAINED and readings.water_level_percent > 0:
                self._water.start_drain()
            if self._water.tick(flow_available) == WaterState.DRAINED:
                next_phase = ControlPhase.CANCELLING_COOL
        elif phase == ControlPhase.CANCELLING_COOL:
            if readings.water_level_percent > self._program.max_unlock_water_percent:
                next_phase = ControlPhase.CANCELLING_DRAIN
            elif self._safe_for_release(self._cool(readings)):
                self._sensors.update(door_locked=False)
                self._machine.dispatch(MachineEvent.CANCEL)
                self._control_phase = ControlPhase.NONE
                return

        if self._propagate_child_fault():
            return
        if self._shutdown_seconds - self._shutdown_started_at >= CANCEL_SHUTDOWN_TIMEOUT_SECONDS:
            self._trip(FaultSource.CYCLE, CycleFaultCode.CANCEL_TIMEOUT)
        elif next_phase == ControlPhase.CANCELLING_DRAIN:
            self._begin_cancel_drain()
            self._propagate_child_fault()
        elif next_phase is not None:
            self._control_phase = next_phase

    def _begin_cancel_drain(self) -> None:
        if self._water.state != WaterState.DRAINING:
            self._water.start_drain()
        self._control_phase = ControlPhase.CANCELLING_DRAIN

    def reset(self) -> CycleStatus:
        if CycleCommand.RESET not in self._allowed_commands():
            raise RuntimeError("Only a faulted or completed cycle or a cancelled cycle may be reset")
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
            speed, _ = _motor_target(self._stage, self._program)
            self._motor.start(speed)
        elif stage in _AFTER_STOP:
            self._motor.stop()
        self._propagate_child_fault()

    def _set_stage(self, stage: CycleStage) -> None:
        self._stage = stage
        self._stage_started_at = self._elapsed_seconds
        self._seconds_at_speed = 0
        if stage == CycleStage.RINSE_FILL:
            self._current_rinse_number = self._rinses_completed + 1
        elif stage not in _RINSE_STAGES:
            self._current_rinse_number = None

    def _rearm_fill_if_needed(self) -> None:
        if (
            self._water.state == WaterState.FILLED
            and self._sensors.read().water_level_percent < self._water.target_level
        ):
            self._water.start_fill()

    def _tick_fill(self, flow_available: bool) -> None:
        self._rearm_fill_if_needed()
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

    def _rearm_heat_if_needed(self) -> None:
        target = self._heater.target_temperature_c
        if (
            self._heater.state == HeatingState.TARGET_REACHED
            and self._sensors.read().water_temperature_c < target
        ):
            self._heater.start(target)

    def _tick_heat(self, heat_available: bool) -> None:
        self._rearm_heat_if_needed()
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

    def _tick_motor_run(self, readings: SensorReadings, speed_change_available: bool) -> None:
        speed, duration = _motor_target(self._stage, self._program)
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

    def _cool(self, readings: SensorReadings) -> SensorReadings:
        if readings.water_temperature_c <= self._program.max_unlock_temperature_c:
            return readings
        return self._sensors.update(
            water_temperature_c=max(
                AMBIENT_TEMPERATURE_C,
                readings.water_temperature_c - COOLING_RATE_C_PER_SECOND,
            )
        )

    def _tick_cool_down(self, readings: SensorReadings) -> None:
        if self._safe_for_release(self._cool(readings)):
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

    def _interlock_fault(
        self, readings: SensorReadings, *, check_stage: bool = True
    ) -> CycleFaultCode | None:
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
        if not check_stage:
            return None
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

    def _check_interlocks(self, readings: SensorReadings, *, check_stage: bool = True) -> bool:
        fault = self._interlock_fault(readings, check_stage=check_stage)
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
        self._fault = CycleFault(
            source, code, self._stage, self._elapsed_seconds,
            self._simulated_elapsed_seconds, self._control_phase,
        )
        self._machine.dispatch(MachineEvent.FAULT)
        self._control_phase = ControlPhase.NONE
        self._water.stop()
        self._heater.stop()
        self._motor.inhibit_drive()

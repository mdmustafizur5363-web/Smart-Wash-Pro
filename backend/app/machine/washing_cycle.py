"""Orchestrate one virtual washing cycle with explicit one-second ticks."""

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from backend.app.machine.fault_injection import FaultEffects, FaultScenario, VirtualResource
from backend.app.machine.heating import MIN_HEATING_WATER_PERCENT, HeatingState, WaterHeatingEngine
from backend.app.machine.load_detection import assess_load
from backend.app.machine.motor import (
    MOTOR_RAMP_TIMEOUT_SECONDS,
    MotorFault,
    MotorSimulationEngine,
    MotorState,
)
from backend.app.machine.safety import (
    CycleFaultCode,
    FaultCode,
    FaultSource,
    SafetyContext,
    SafetyIssue,
    SafetyState,
    SafetyStatus,
    VirtualOperation,
    evaluate_safety,
    feedback_issues,
    release_issue,
    verify_outputs,
)
from backend.app.machine.sensors import (
    SensorChannel,
    SensorFeedback,
    SensorHealth,
    SensorReadings,
    VirtualSensorEngine,
)
from backend.app.machine.state_machine import WashingMachineStateMachine
from backend.app.machine.states import MachineEvent, MachineState
from backend.app.machine.wash_program import AMBIENT_TEMPERATURE_C, WashingProgram
from backend.app.machine.water_management import WaterManagementEngine, WaterState, validate_custom_fill_target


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


@dataclass(frozen=True, slots=True)
class CycleFault:
    source: FaultSource
    code: FaultCode
    stage: CycleStage
    elapsed_seconds: int
    simulated_elapsed_seconds: int
    control_phase: ControlPhase
    feedback_tick: int
    sensor: SensorChannel | None = None


@dataclass(frozen=True, slots=True)
class CycleOutputs:
    inlet_valve_active: bool = False
    drain_pump_active: bool = False
    heater_active: bool = False
    motor_drive_enabled: bool = False

    @property
    def active_operations(self) -> tuple[VirtualOperation, ...]:
        return tuple(operation for operation, enabled in (
            (VirtualOperation.INLET, self.inlet_valve_active),
            (VirtualOperation.DRAIN, self.drain_pump_active),
            (VirtualOperation.HEAT, self.heater_active),
            (VirtualOperation.DRIVE, self.motor_drive_enabled),
        ) if enabled)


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

    def __init__(self, sensors: VirtualSensorEngine, *, fault_scenario: FaultScenario | None = None):
        if fault_scenario is not None and type(fault_scenario) is not FaultScenario:
            raise TypeError("fault_scenario must be a FaultScenario")
        self._sensors = sensors
        self._fault_scenario = fault_scenario
        self._fault_effects = FaultEffects()
        self._machine = WashingMachineStateMachine()
        self._clear_cycle()

    def _clear_cycle(self) -> None:
        self._water = WaterManagementEngine(self._sensors)
        self._heater = WaterHeatingEngine(self._sensors)
        self._motor = MotorSimulationEngine(self._sensors)
        self._program = WashingProgram()
        self._fixed_fill_target_percent: float | None = None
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
        return self._status_from(self._sensors.feedback)

    def _status_from(self, feedback: SensorFeedback) -> CycleStatus:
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
            readings=feedback.readings,
            outputs=self._outputs(feedback),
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

        feedback = self._sensors.feedback
        status = self._status_from(feedback)
        flow, heat, speed_change = self._progress_availability
        thermal_feedback = self._sensors.can_advance(SensorChannel.WATER_TEMPERATURE)
        return estimate_progress(
            EstimateInputs(
                status=status,
                program=self._program,
                fixed_fill_target_percent=self._fixed_fill_target_percent,
                water_state=self._water.state,
                water_elapsed=self._water.elapsed_seconds,
                heater_state=self._heater.state,
                heater_elapsed=self._heater.elapsed_seconds,
                motor_state=self._motor.state,
                motor_elapsed=self._motor.elapsed_seconds,
                dwell_elapsed=self._seconds_at_speed,
                shutdown_elapsed=self._shutdown_seconds - self._shutdown_started_at,
                flow_available=flow and self._sensors.can_advance(SensorChannel.WATER_LEVEL),
                heat_available=heat and thermal_feedback,
                speed_change_available=speed_change and self._sensors.can_advance(SensorChannel.DRUM_SPEED),
                safe_to_estimate=not self._safety_issues(feedback) and (
                    thermal_feedback
                    or feedback.readings.water_temperature_c <= self._program.max_unlock_temperature_c
                ),
            ),
            self._frozen_progress,
        )

    @property
    def safety(self) -> SafetyStatus:
        """Read-only safety observation from the same virtual sensor snapshot as status."""
        feedback = self._sensors.feedback
        hazards = self._safety_issues(feedback)
        permitted = self._outputs(feedback).active_operations
        recovery = release_issue(feedback, self._program)
        reset_eligible = CycleCommand.RESET in self._allowed_commands() and self._reset_blocker(feedback) is None
        secondary = ()
        state = SafetyState.INHIBITED if hazards else SafetyState.CLEAR
        if self._fault is not None:
            state = SafetyState.FAULT_LATCHED
            primary = SafetyIssue(self._fault.source, self._fault.code, self._fault.sensor)
            observed = (*hazards, *self._child_faults())
            secondary = tuple(dict.fromkeys(
                issue for issue in observed if issue != primary and issue.code is not MotorFault.DRIVE_INHIBITED
            ))
        release_phase = self._control_phase == ControlPhase.CANCELLING_COOL or (
            self._active and self._control_phase == ControlPhase.NONE and self._stage == CycleStage.COOL_DOWN
        )
        if release_phase and not hazards and recovery is None:
            permitted += (VirtualOperation.RELEASE,)
        return SafetyStatus(
            state=state,
            feedback=feedback,
            active_hazards=hazards,
            first_fault=self._fault,
            secondary_hazards=secondary,
            inhibited_operations=tuple(operation for operation in VirtualOperation if operation not in permitted),
            reset_eligible=reset_eligible,
            blocked_resources=tuple(
                resource for resource in VirtualResource if resource in self._fault_effects.blocked_resources
            ),
        )

    def _safety_issues(
        self, feedback: SensorFeedback, *, check_stage: bool | None = None,
    ) -> tuple[SafetyIssue, ...]:
        phase = self._control_phase
        operating = self._active or self._machine.state == MachineState.PAUSED
        if check_stage is None:
            check_stage = phase in (ControlPhase.NONE, ControlPhase.PAUSING) or (
                phase == ControlPhase.CANCELLING_STOP and self._motor.state != MotorState.IDLE
            )
        stage_checks = operating and check_stage
        motion_expected = self._motor.state == MotorState.FAULT or (
            self._motor.state != MotorState.IDLE
            and VirtualOperation.DRIVE in self._permitted_operations()
        )
        issues = evaluate_safety(
            feedback, self._program,
            SafetyContext(
                operating=operating,
                motion_expected=motion_expected,
                recovery_lock_required=self._fault is not None and release_issue(
                    feedback, self._program,
                ) is not None,
                heating_required=stage_checks and self._stage == CycleStage.WASH_HEAT and (
                    self._heater.state == HeatingState.HEATING
                    or feedback.readings.water_temperature_c < self._heater.target_temperature_c
                ),
                agitation_water_required=stage_checks and self._stage in _AGITATION_STAGES,
                spin_water_limit_required=stage_checks and self._stage in (CycleStage.SPIN, CycleStage.SPIN_STOP),
                release_water_limit_required=stage_checks and self._stage == CycleStage.COOL_DOWN,
            ),
        )
        if not issues and self._active and phase == ControlPhase.NONE:
            issue = verify_outputs(
                feedback, self._native_operations().active_operations, self._permitted_operations(),
            )
            if issue is not None:
                return (issue,)
        return issues

    def _permitted_operations(self) -> tuple[VirtualOperation, ...]:
        phase = self._control_phase
        if phase in (ControlPhase.PAUSING, ControlPhase.CANCELLING_STOP):
            return (VirtualOperation.DRIVE,)
        if phase == ControlPhase.CANCELLING_DRAIN:
            return (VirtualOperation.DRAIN,)
        if phase != ControlPhase.NONE or not self._active:
            return ()

        if self._stage in _MOTOR_STAGES:
            return (VirtualOperation.DRIVE,)
        if self._stage in _FILL_STAGES:
            return (VirtualOperation.INLET,)
        if self._stage in _DRAIN_STAGES:
            return (VirtualOperation.DRAIN,)
        if self._stage == CycleStage.WASH_HEAT:
            return (VirtualOperation.HEAT,)
        return ()

    def _native_operations(self) -> CycleOutputs:
        return CycleOutputs(
            inlet_valve_active=self._water.inlet_valve_active,
            drain_pump_active=self._water.drain_pump_active,
            heater_active=self._heater.heater_active,
            motor_drive_enabled=self._motor.drive_enabled,
        )

    def _outputs(self, feedback: SensorFeedback) -> CycleOutputs:
        permitted = self._permitted_operations()
        if not permitted or self._safety_issues(feedback):
            return CycleOutputs()

        native = self._native_operations()
        if self._control_phase == ControlPhase.NONE:
            return native

        # Pausing and cancellation can freeze a normal child operation.
        return CycleOutputs(
            drain_pump_active=VirtualOperation.DRAIN in permitted and native.drain_pump_active,
            motor_drive_enabled=VirtualOperation.DRIVE in permitted and native.motor_drive_enabled,
        )

    def _checked_status(self) -> CycleStatus:
        feedback = self._sensors.feedback
        status = self._status_from(feedback)
        issue = verify_outputs(feedback, status.outputs.active_operations, self._permitted_operations())
        if issue is not None:
            self._trip_issue(issue)
            return self.status
        return status

    def start(self, program: WashingProgram, *, fixed_fill_target_percent: float | None = None) -> CycleStatus:
        if self._machine.state != MachineState.IDLE:
            raise RuntimeError("Reset the cycle before starting a new program")
        if type(program) is not WashingProgram:
            raise TypeError("program must be a WashingProgram")

        feedback = self._sensors.feedback
        issues = feedback_issues(feedback)
        if issues:
            self._trip_issue(issues[0])
            return self._checked_status()
        readings = feedback.readings
        if not assess_load(readings).load_accepted:
            raise ValueError("Laundry load must be nonempty and within capacity")
        if not readings.door_closed or not readings.door_locked:
            raise ValueError("Door closure and independent lock confirmation are required")

        if fixed_fill_target_percent is not None:
            fixed_fill_target_percent = validate_custom_fill_target(fixed_fill_target_percent)
            minimum = program.min_agitation_water_percent
            if program.target_temperature_c is not None:
                minimum = max(minimum, MIN_HEATING_WATER_PERCENT)
            if fixed_fill_target_percent < minimum:
                raise ValueError("Fill target is below the program's safe water requirement")

        self._program = program
        self._fixed_fill_target_percent = fixed_fill_target_percent
        self._machine.dispatch(MachineEvent.START)
        if self._check_interlocks():
            self._motor.tick()
            if not self._propagate_child_fault():
                self._enter(CycleStage.WASH_FILL)
        return self._checked_status()

    def pause(self) -> CycleStatus:
        self._require_command(CycleCommand.PAUSE)
        if not self._check_control_safety():
            return self._checked_status()

        self._frozen_progress = self.progress
        self._shutdown_started_at = self._shutdown_seconds
        self._interrupted_ramp_seconds = 0
        if self._motor.state == MotorState.RAMPING:
            self._interrupted_ramp_seconds = self._motor.elapsed_seconds
        self._control_phase = ControlPhase.PAUSING
        self._motor.stop()
        self._propagate_child_fault()
        return self._checked_status()

    def resume(self) -> CycleStatus:
        self._require_command(CycleCommand.RESUME)
        if not self._check_control_safety():
            return self._checked_status()

        if self._stage in _FILL_STAGES:
            self._rearm_fill_if_needed()
        elif self._stage == CycleStage.WASH_HEAT:
            self._rearm_heat_if_needed()
        if self._propagate_child_fault():
            return self._checked_status()

        event = MachineEvent.RESUME
        if self._stage == CycleStage.WASH_FILL:
            event = MachineEvent.RESUME_PREPARATION
        self._machine.dispatch(event)
        self._frozen_progress = None
        if self._stage in _STOP_FOR_STAGE:
            speed, _ = _motor_target(self._stage, self._program)
            self._motor.start(speed, ramp_elapsed_seconds=self._interrupted_ramp_seconds)
            self._propagate_child_fault()
        return self._checked_status()

    def cancel(self) -> CycleStatus:
        self._require_command(CycleCommand.CANCEL)
        if not self._check_control_safety():
            return self._checked_status()

        if self._frozen_progress is None:
            self._frozen_progress = self.progress
        self._shutdown_started_at = self._shutdown_seconds
        self._control_phase = ControlPhase.CANCELLING_STOP
        if self._water.state != WaterState.DRAINING:
            self._water.stop()
        self._heater.stop()
        self._motor.stop()
        self._propagate_child_fault()
        return self._checked_status()

    def _check_control_safety(self) -> bool:
        return self._check_interlocks() and not self._propagate_child_fault()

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

        tick = self._sensors.tick + 1
        effects = self._fault_scenario.effects_at(tick) if self._fault_scenario else FaultEffects()
        blocked = effects.blocked_resources
        self._sensors.begin_feedback_tick(tick, effects.modes, effects.overrides)
        self._fault_effects = effects
        try:
            self._advance(
                flow_available and VirtualResource.FLOW not in blocked,
                heat_available and VirtualResource.HEAT not in blocked,
                speed_change_available and VirtualResource.MOTION not in blocked,
            )
        finally:
            self._sensors.end_feedback_tick()
        return self._checked_status()

    def _advance(self, flow_available: bool, heat_available: bool, speed_change_available: bool) -> None:
        if self._active or self._machine.state == MachineState.PAUSED:
            self._progress_availability = (flow_available, heat_available, speed_change_available)

        if self._machine.state == MachineState.FAULT:
            if self._sensors.feedback.sample(SensorChannel.DRUM_SPEED).health == SensorHealth.HEALTHY:
                self._motor.tick()
            return
        if self._machine.state == MachineState.IDLE:
            if not feedback_issues(self._sensors.feedback):
                self._motor.tick()
                self._propagate_child_fault()
            return
        if self._control_phase != ControlPhase.NONE:
            self._shutdown_seconds += 1
            if self._control_phase == ControlPhase.PAUSING:
                self._tick_pause(speed_change_available)
            else:
                self._tick_cancel(flow_available, speed_change_available)
            return
        if self._machine.state == MachineState.PAUSED:
            self._paused_seconds += 1
            self._check_control_safety()
            return
        if not self._active:
            return

        self._elapsed_seconds += 1
        readings = self._sensors.read()
        if not self._check_interlocks():
            return
        if self._stage not in _MOTOR_STAGES:
            self._motor.tick()
            if self._propagate_child_fault():
                return

        if self._stage in _FILL_STAGES:
            self._tick_fill(flow_available)
        elif self._stage in _DRAIN_STAGES:
            self._tick_drain(flow_available)
        elif self._stage == CycleStage.WASH_HEAT:
            self._tick_heat(heat_available)
        elif self._stage in _STOP_FOR_STAGE:
            self._tick_motor_run(readings, speed_change_available)
        elif self._stage in _AFTER_STOP:
            if self._tick_motor(speed_change_available) == MotorState.IDLE:
                self._enter(_AFTER_STOP[self._stage])
        elif self._stage == CycleStage.COOL_DOWN:
            self._tick_cool_down(readings)

        if self._active and not self._propagate_child_fault() and self._check_interlocks():
            if self._elapsed_seconds >= self._program.cycle_timeout_seconds:
                self._trip(FaultSource.CYCLE, CycleFaultCode.TIMEOUT)

    def _tick_pause(self, speed_change_available: bool) -> None:
        if not self._check_interlocks():
            return
        state = self._tick_motor(speed_change_available)
        if self._propagate_child_fault() or not self._check_interlocks() or state != MotorState.IDLE:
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
        if not self._check_interlocks(check_stage=braking):
            return
        state = self._tick_motor(speed_change_available)
        if self._propagate_child_fault():
            return

        next_phase = None
        if phase == ControlPhase.CANCELLING_STOP:
            if state == MotorState.IDLE:
                next_phase = ControlPhase.CANCELLING_DRAIN
        elif phase == ControlPhase.CANCELLING_DRAIN:
            if self._water.state == WaterState.DRAINED and readings.water_level_percent > 0:
                self._water.start_drain()
            if self._tick_water(flow_available) == WaterState.DRAINED:
                next_phase = ControlPhase.CANCELLING_COOL
        elif phase == ControlPhase.CANCELLING_COOL:
            if readings.water_level_percent > self._program.max_unlock_water_percent:
                next_phase = ControlPhase.CANCELLING_DRAIN
            else:
                self._cool(readings)
                if self._try_release():
                    self._machine.dispatch(MachineEvent.CANCEL)
                    self._control_phase = ControlPhase.NONE
                    return
                if self._fault is not None:
                    return

        if self._propagate_child_fault() or not self._check_interlocks(check_stage=braking):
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

    def _reset_blocker(self, feedback: SensorFeedback) -> str | None:
        issue = release_issue(feedback, self._program)
        if issue is not None:
            if issue.code == CycleFaultCode.INVALID_LOAD:
                return "clearing the simulated overload"
            return f"safe readings and verified simulated release ({issue.code})"
        if feedback.readings.door_locked and not self._sensors.can_accept_external_update(SensorChannel.DOOR_LOCKED):
            return "a simulated lock channel that can confirm release"
        if self._fault is not None and self._fault_effects.blocked_resources:
            return "recovery of the blocked simulation resources"
        return None

    def reset(self) -> CycleStatus:
        if CycleCommand.RESET not in self._allowed_commands():
            raise RuntimeError("Only a faulted or completed cycle or a cancelled cycle may be reset")
        blocker = self._reset_blocker(self._sensors.feedback)
        if blocker is not None:
            raise RuntimeError(f"Reset requires {blocker}")

        if self._sensors.update(door_locked=False).door_locked:
            raise RuntimeError("Reset requires confirmed simulated lock release")
        self._machine.dispatch(MachineEvent.RESET)
        self._clear_cycle()
        return self.status

    def _enter(self, stage: CycleStage) -> None:
        if self._elapsed_seconds >= self._program.cycle_timeout_seconds:
            self._trip(FaultSource.CYCLE, CycleFaultCode.TIMEOUT)
            return

        self._set_stage(stage)
        if not self._check_interlocks():
            return
        if (
            self._water.active
            or self._heater.state == HeatingState.HEATING
            or (stage not in _AFTER_STOP and self._motor.state != MotorState.IDLE)
        ):
            self._trip(FaultSource.CYCLE, CycleFaultCode.INCOMPATIBLE_ACTUATORS)
            return

        if stage in _FILL_STAGES:
            self._water.start_fill(target_percent=self._fixed_fill_target_percent)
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

    def _tick_water(self, flow_available: bool) -> WaterState:
        available = self._sensors.operation_can_advance(
            SensorChannel.WATER_LEVEL,
            available=flow_available,
            change_expected=self._water.inlet_valve_active or self._water.drain_pump_active,
        )
        return self._water.tick(available)

    def _tick_motor(self, speed_change_available: bool) -> MotorState:
        available = self._sensors.operation_can_advance(
            SensorChannel.DRUM_SPEED,
            available=speed_change_available,
            change_expected=self._motor.drive_enabled
            and self._sensors.read().spin_speed_rpm != self._motor.target_speed_rpm,
        )
        return self._motor.tick(speed_change_available=available)

    def _rearm_fill_if_needed(self) -> None:
        if (
            self._water.state == WaterState.FILLED
            and self._sensors.read().water_level_percent < self._water.target_level
        ):
            self._water.start_fill(target_percent=self._fixed_fill_target_percent)

    def _tick_fill(self, flow_available: bool) -> None:
        self._rearm_fill_if_needed()
        if self._tick_water(flow_available) != WaterState.FILLED:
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
        available = self._sensors.operation_can_advance(
            SensorChannel.WATER_TEMPERATURE,
            available=heat_available,
            change_expected=self._heater.heater_active,
        )
        if self._heater.tick(heat_available=available) == HeatingState.TARGET_REACHED:
            self._enter(CycleStage.WASH_AGITATE)

    def _tick_drain(self, flow_available: bool) -> None:
        if self._tick_water(flow_available) != WaterState.DRAINED:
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
        state = self._tick_motor(speed_change_available)
        if state == MotorState.FAULT or not self._check_interlocks():
            return
        if already_at_speed and state == MotorState.RUNNING:
            self._seconds_at_speed += 1
            if self._seconds_at_speed >= duration:
                self._enter(_STOP_FOR_STAGE[self._stage])
                return

        stage_seconds = self._elapsed_seconds - self._stage_started_at
        if stage_seconds >= duration + MOTOR_RAMP_TIMEOUT_SECONDS:
            self._trip(FaultSource.CYCLE, CycleFaultCode.MOTOR_STAGE_TIMEOUT)

    def _cool(self, readings: SensorReadings) -> None:
        if readings.water_temperature_c > self._program.max_unlock_temperature_c:
            self._sensors.update(
                water_temperature_c=max(
                    AMBIENT_TEMPERATURE_C,
                    readings.water_temperature_c - COOLING_RATE_C_PER_SECOND,
                )
            )

    def _tick_cool_down(self, readings: SensorReadings) -> None:
        self._cool(readings)
        if self._try_release():
            self._machine.dispatch(MachineEvent.COMPLETE)
            self._set_stage(CycleStage.COMPLETE)

    def _try_release(self) -> bool:
        issue = release_issue(self._sensors.feedback, self._program)
        if issue is not None:
            if issue.code != CycleFaultCode.UNSAFE_RELEASE:
                self._trip_issue(issue)
            return False
        if self._sensors.update(door_locked=False).door_locked:
            self._trip(FaultSource.SAFETY, CycleFaultCode.LOCK_RELEASE_FAILED, SensorChannel.DOOR_LOCKED)
            return False
        return True

    def _check_interlocks(self, *, check_stage: bool = True) -> bool:
        issues = self._safety_issues(self._sensors.feedback, check_stage=check_stage)
        if issues:
            self._trip_issue(issues[0])
            return False
        return True

    def _child_faults(self) -> tuple[SafetyIssue, ...]:
        return tuple(
            SafetyIssue(source, fault)
            for source, fault in (
                (FaultSource.WATER, self._water.fault),
                (FaultSource.HEATER, self._heater.fault),
                (FaultSource.MOTOR, self._motor.fault),
            )
            if fault is not None
        )

    def _propagate_child_fault(self) -> bool:
        issues = self._child_faults()
        if issues:
            self._trip_issue(issues[0])
            return True
        return False

    def _trip_issue(self, issue: SafetyIssue) -> None:
        self._trip(issue.source, issue.code, issue.sensor)

    def _trip(
        self, source: FaultSource, code: FaultCode, sensor: SensorChannel | None = None,
    ) -> None:
        if self._fault is not None:
            return
        self._fault = CycleFault(
            source, code, self._stage, self._elapsed_seconds,
            self._simulated_elapsed_seconds, self._control_phase, self._sensors.tick, sensor,
        )
        self._machine.dispatch(MachineEvent.FAULT)
        self._control_phase = ControlPhase.NONE
        self._water.stop()
        self._heater.stop()
        self._motor.inhibit_drive()

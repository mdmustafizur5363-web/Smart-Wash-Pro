"""Read-only duration estimates for the one-second virtual washing cycle."""

from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from math import ceil

from backend.app.machine.heating import HEATING_RATE_C_PER_SECOND, HEATING_TIMEOUT_SECONDS, HeatingState
from backend.app.machine.load_detection import assess_load
from backend.app.machine.motor import (
    ACCELERATION_RPM_PER_SECOND,
    DECELERATION_RPM_PER_SECOND,
    MOTOR_RAMP_TIMEOUT_SECONDS,
    MOTOR_STOP_TIMEOUT_SECONDS,
    MotorState,
)
from backend.app.machine.states import MachineState
from backend.app.machine.wash_program import WashingProgram
from backend.app.machine.washing_cycle import (
    CANCEL_SHUTDOWN_TIMEOUT_SECONDS,
    COOLING_RATE_C_PER_SECOND,
    ControlPhase,
    CycleFault,
    CycleStage,
    CycleStatus,
    _AFTER_STOP,
    _AGITATION_STAGES,
    _DRAIN_STAGES,
    _FILL_STAGES,
    _motor_target,
    _RINSE_STAGES,
    _STOP_FOR_STAGE,
)
from backend.app.machine.water_management import (
    DRAIN_RATE,
    DRAIN_TIMEOUT,
    FILL_RATE,
    FILL_TIMEOUT,
    TARGET_LEVELS,
    WaterState,
)


class EstimateStatus(StrEnum):
    IDLE = "idle"
    ESTIMATED = "estimated"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    DEADLINE_LIMITED = "deadline_limited"
    FROZEN = "frozen"
    CANCELLING = "cancelling"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAULTED = "faulted"


@dataclass(frozen=True, slots=True)
class CycleProgress:
    """Immutable progress. Durations are simulated seconds and estimates may be absent."""

    state: MachineState
    control_phase: ControlPhase
    stage: CycleStage
    current_rinse_number: int | None
    total_rinses: int
    rinses_completed: int
    active_elapsed_seconds: int
    paused_elapsed_seconds: int
    shutdown_elapsed_seconds: int
    stage_elapsed_seconds: int
    simulated_elapsed_seconds: int
    estimate_status: EstimateStatus
    estimated_stage_remaining_seconds: int | None = None
    estimated_total_cycle_seconds: int | None = None
    estimated_remaining_cycle_seconds: int | None = None
    overall_progress_percent: float | None = None
    stage_progress_percent: float | None = None
    remaining_active_safety_seconds: int | None = None
    remaining_shutdown_safety_seconds: int | None = None
    current_shutdown_elapsed_seconds: int | None = None
    estimated_shutdown_remaining_seconds: int | None = None
    shutdown_progress_percent: float | None = None
    shutdown_estimate_status: EstimateStatus | None = None
    fault: CycleFault | None = None

    def to_dict(self) -> dict[str, object]:
        """Return detached data that can be passed to the standard JSON encoder."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class EstimateInputs:
    status: CycleStatus
    program: WashingProgram
    water_state: WaterState
    water_elapsed: int
    heater_state: HeatingState
    heater_elapsed: int
    motor_state: MotorState
    motor_elapsed: int
    dwell_elapsed: int
    shutdown_elapsed: int
    flow_available: bool
    heat_available: bool
    speed_change_available: bool
    safe_to_estimate: bool
    fixed_fill_target_percent: float | None = None


@dataclass(frozen=True, slots=True)
class _ProjectedReadings:
    water: float
    temperature: float
    rpm: int


@dataclass(frozen=True, slots=True)
class _StageEstimate:
    seconds: int
    readings: _ProjectedReadings
    ramp_seconds: int = 0


def _percent(elapsed: int, remaining: int) -> float:
    return 100.0 * elapsed / (elapsed + remaining)


def _scalar_ticks(value: float, target: float, step: float) -> int:
    """Count the simulator's float increments to a clamped endpoint."""
    increasing = step > 0
    # Valid readings are nonnegative and the largest reading bounds the distance.
    limit = ceil(max(value, target) / abs(step)) + 2
    for ticks in range(limit):
        reached = value >= target if increasing else value <= target
        if reached:
            return ticks
        value += step
    raise AssertionError("Validated scalar projection did not reach its endpoint")


def _route(program: WashingProgram) -> list[tuple[CycleStage, int | None]]:
    route = [(CycleStage.WASH_FILL, None)]
    if program.target_temperature_c is not None:
        route.append((CycleStage.WASH_HEAT, None))
    route.extend(
        (stage, None) for stage in (CycleStage.WASH_AGITATE, CycleStage.WASH_STOP, CycleStage.WASH_DRAIN)
    )
    route.extend(
        (stage, rinse)
        for rinse in range(1, program.rinse_count + 1)
        for stage in _RINSE_STAGES
    )
    route.extend((stage, None) for stage in (CycleStage.SPIN, CycleStage.SPIN_STOP, CycleStage.COOL_DOWN))
    return route


def _stage_estimate(
    stage: CycleStage,
    readings: _ProjectedReadings,
    inputs: EstimateInputs,
    fill_target: float,
    *,
    current: bool,
) -> _StageEstimate | None:
    program = inputs.program
    if stage in _FILL_STAGES:
        ticks = _scalar_ticks(readings.water, fill_target, FILL_RATE)
        if ticks and not inputs.flow_available:
            return None
        return _StageEstimate(max(1, ticks), replace(readings, water=max(readings.water, fill_target)))
    if stage in _DRAIN_STAGES:
        ticks = _scalar_ticks(readings.water, 0.0, -DRAIN_RATE)
        if ticks and not inputs.flow_available:
            return None
        return _StageEstimate(max(1, ticks), replace(readings, water=0))
    if stage == CycleStage.WASH_HEAT:
        target = program.target_temperature_c
        assert target is not None
        ticks = _scalar_ticks(readings.temperature, target, HEATING_RATE_C_PER_SECOND)
        if ticks and not inputs.heat_available:
            return None
        return _StageEstimate(
            max(1, ticks), replace(readings, temperature=max(readings.temperature, target)),
        )
    if stage in _AGITATION_STAGES and readings.water < program.min_agitation_water_percent:
        return None
    if stage in _STOP_FOR_STAGE:
        target, duration = _motor_target(stage, program)
        if stage == CycleStage.SPIN and readings.water > program.max_spin_water_percent:
            return None
        rate = ACCELERATION_RPM_PER_SECOND if target >= readings.rpm else DECELERATION_RPM_PER_SECOND
        ramp = ceil(abs(target - readings.rpm) / rate)
        if ramp and not inputs.speed_change_available:
            return None
        already_running = current and inputs.motor_state == MotorState.RUNNING and readings.rpm == target
        ramp = 0 if already_running else max(1, ramp)
        dwell = duration - inputs.dwell_elapsed if current else duration
        return _StageEstimate(ramp + dwell, replace(readings, rpm=target), ramp_seconds=ramp)
    if stage in _AFTER_STOP:
        ticks = ceil(readings.rpm / DECELERATION_RPM_PER_SECOND)
        if ticks and not inputs.speed_change_available:
            return None
        return _StageEstimate(max(1, ticks), replace(readings, rpm=0))
    if readings.water > program.max_unlock_water_percent:
        return None
    ticks = _scalar_ticks(
        readings.temperature, program.max_unlock_temperature_c, -COOLING_RATE_C_PER_SECOND,
    )
    return _StageEstimate(max(1, ticks), readings)


def _fits_current_stage(estimate: _StageEstimate, inputs: EstimateInputs) -> bool:
    stage = inputs.status.stage
    if stage in _FILL_STAGES:
        elapsed = inputs.water_elapsed if inputs.water_state == WaterState.FILLING else 0
        return estimate.seconds <= FILL_TIMEOUT - elapsed
    if stage in _DRAIN_STAGES:
        return estimate.seconds <= DRAIN_TIMEOUT - inputs.water_elapsed
    if stage == CycleStage.WASH_HEAT:
        elapsed = inputs.heater_elapsed if inputs.heater_state == HeatingState.HEATING else 0
        return estimate.seconds <= HEATING_TIMEOUT_SECONDS - elapsed
    if stage in _STOP_FOR_STAGE:
        _, duration = _motor_target(stage, inputs.program)
        elapsed = inputs.motor_elapsed if inputs.motor_state == MotorState.RAMPING else 0
        return (
            estimate.ramp_seconds <= MOTOR_RAMP_TIMEOUT_SECONDS - elapsed
            and estimate.seconds <= duration + MOTOR_RAMP_TIMEOUT_SECONDS - inputs.status.stage_elapsed_seconds
        )
    if stage in _AFTER_STOP and inputs.motor_state == MotorState.STOPPING:
        return estimate.seconds <= MOTOR_STOP_TIMEOUT_SECONDS - inputs.motor_elapsed
    return True


def _normal_estimate(
    base: CycleProgress, inputs: EstimateInputs, readings: _ProjectedReadings
) -> CycleProgress:
    if not inputs.safe_to_estimate:
        return base

    status = inputs.status
    load = assess_load(status.readings)
    fill_target = inputs.fixed_fill_target_percent or TARGET_LEVELS[load.category]
    current_target = fill_target
    if status.stage in _FILL_STAGES and (
        inputs.water_state != WaterState.FILLED or readings.water >= status.water_target_percent
    ):
        current_target = status.water_target_percent

    current = _stage_estimate(status.stage, readings, inputs, current_target, current=True)
    if current is None:
        return base
    active_budget = status.remaining_cycle_seconds
    assert active_budget is not None
    if not _fits_current_stage(current, inputs) or current.seconds > active_budget:
        return replace(base, estimate_status=EstimateStatus.DEADLINE_LIMITED)

    base = replace(
        base,
        estimated_stage_remaining_seconds=current.seconds,
        stage_progress_percent=_percent(status.stage_elapsed_seconds, current.seconds),
    )
    route = _route(inputs.program)
    current_index = route.index((status.stage, status.current_rinse_number))
    remaining = current.seconds
    projected = current.readings
    for stage, _ in route[current_index + 1:]:
        if remaining >= active_budget:
            return replace(base, estimate_status=EstimateStatus.DEADLINE_LIMITED)
        estimate = _stage_estimate(stage, projected, inputs, fill_target, current=False)
        if estimate is None:
            return replace(base, estimate_status=EstimateStatus.PARTIAL)
        remaining += estimate.seconds
        projected = estimate.readings

    if remaining > active_budget:
        return replace(base, estimate_status=EstimateStatus.DEADLINE_LIMITED)
    return replace(
        base,
        estimate_status=EstimateStatus.ESTIMATED,
        estimated_total_cycle_seconds=status.elapsed_seconds + remaining,
        estimated_remaining_cycle_seconds=remaining,
        overall_progress_percent=_percent(status.elapsed_seconds, remaining),
    )


def _shutdown_estimate(
    base: CycleProgress, inputs: EstimateInputs, readings: _ProjectedReadings
) -> CycleProgress:
    phase = inputs.status.control_phase
    stop_elapsed = inputs.motor_elapsed if inputs.motor_state == MotorState.STOPPING else 0
    stop_budget = MOTOR_STOP_TIMEOUT_SECONDS - stop_elapsed
    shutdown_budget = CANCEL_SHUTDOWN_TIMEOUT_SECONDS - inputs.shutdown_elapsed
    if phase == ControlPhase.PAUSING:
        shutdown_budget = stop_budget if inputs.motor_state == MotorState.STOPPING else None
    base = replace(
        base,
        remaining_shutdown_safety_seconds=shutdown_budget,
        current_shutdown_elapsed_seconds=inputs.shutdown_elapsed,
        shutdown_estimate_status=EstimateStatus.UNAVAILABLE,
    )
    if not inputs.safe_to_estimate:
        return base

    remaining = 0
    if phase in (ControlPhase.PAUSING, ControlPhase.CANCELLING_STOP):
        ticks = ceil(readings.rpm / DECELERATION_RPM_PER_SECOND)
        if ticks and not inputs.speed_change_available:
            return base
        remaining = max(1, ticks)
        if remaining > stop_budget:
            return replace(base, shutdown_estimate_status=EstimateStatus.DEADLINE_LIMITED)
    if phase != ControlPhase.PAUSING:
        drain_needed = (
            phase != ControlPhase.CANCELLING_COOL
            or readings.water > inputs.program.max_unlock_water_percent
        )
        if drain_needed:
            ticks = _scalar_ticks(readings.water, 0.0, -DRAIN_RATE)
            if ticks and not inputs.flow_available:
                return base
            drain_elapsed = inputs.water_elapsed if inputs.water_state == WaterState.DRAINING else 0
            if max(1, ticks) > DRAIN_TIMEOUT - drain_elapsed:
                return replace(base, shutdown_estimate_status=EstimateStatus.DEADLINE_LIMITED)
            remaining += max(1, ticks)
            if phase == ControlPhase.CANCELLING_COOL:
                remaining += 1  # The controller rearms the drain before its first work tick.
        cool = _scalar_ticks(
            readings.temperature, inputs.program.max_unlock_temperature_c, -COOLING_RATE_C_PER_SECOND,
        )
        remaining += max(1, cool)

    if shutdown_budget is not None and remaining > shutdown_budget:
        return replace(base, shutdown_estimate_status=EstimateStatus.DEADLINE_LIMITED)
    return replace(
        base,
        estimated_shutdown_remaining_seconds=remaining,
        shutdown_progress_percent=_percent(inputs.shutdown_elapsed, remaining),
        shutdown_estimate_status=EstimateStatus.ESTIMATED,
    )


def estimate_progress(inputs: EstimateInputs, interrupted: CycleProgress | None) -> CycleProgress:
    """Project timing from a single controller snapshot without running any child engine."""
    status = inputs.status
    base = CycleProgress(
        state=status.state,
        control_phase=status.control_phase,
        stage=status.stage,
        current_rinse_number=status.current_rinse_number,
        total_rinses=0 if status.state == MachineState.IDLE else inputs.program.rinse_count,
        rinses_completed=status.rinses_completed,
        active_elapsed_seconds=status.elapsed_seconds,
        paused_elapsed_seconds=status.paused_seconds,
        shutdown_elapsed_seconds=status.shutdown_seconds,
        stage_elapsed_seconds=status.stage_elapsed_seconds,
        simulated_elapsed_seconds=status.simulated_elapsed_seconds,
        remaining_active_safety_seconds=status.remaining_cycle_seconds,
        estimate_status=EstimateStatus.UNAVAILABLE,
        fault=status.fault,
    )
    if status.state == MachineState.IDLE:
        return replace(base, estimate_status=EstimateStatus.IDLE, overall_progress_percent=0.0)
    if status.state == MachineState.FAULT:
        return replace(base, estimate_status=EstimateStatus.FAULTED)
    if status.state == MachineState.COMPLETED:
        return replace(
            base,
            estimate_status=EstimateStatus.COMPLETED,
            estimated_stage_remaining_seconds=0,
            estimated_total_cycle_seconds=status.elapsed_seconds,
            estimated_remaining_cycle_seconds=0,
            overall_progress_percent=100.0,
            stage_progress_percent=100.0,
        )

    if interrupted is not None:
        base = replace(
            base,
            overall_progress_percent=interrupted.overall_progress_percent,
            stage_progress_percent=interrupted.stage_progress_percent,
        )
    if status.state == MachineState.CANCELLED:
        return replace(
            base,
            estimate_status=EstimateStatus.CANCELLED,
            current_shutdown_elapsed_seconds=inputs.shutdown_elapsed,
            estimated_shutdown_remaining_seconds=0,
            shutdown_progress_percent=100.0,
            shutdown_estimate_status=EstimateStatus.COMPLETED,
        )

    readings = _ProjectedReadings(
        status.readings.water_level_percent,
        status.readings.water_temperature_c,
        status.readings.spin_speed_rpm,
    )
    if status.control_phase == ControlPhase.PAUSING or (
        status.control_phase == ControlPhase.NONE and status.state == MachineState.PAUSED
    ):
        assert interrupted is not None
        base = replace(
            base,
            estimate_status=EstimateStatus.FROZEN,
            estimated_stage_remaining_seconds=interrupted.estimated_stage_remaining_seconds,
            estimated_total_cycle_seconds=interrupted.estimated_total_cycle_seconds,
            estimated_remaining_cycle_seconds=interrupted.estimated_remaining_cycle_seconds,
        )
        if status.control_phase == ControlPhase.PAUSING:
            return _shutdown_estimate(base, inputs, readings)
        return base
    if status.control_phase != ControlPhase.NONE:
        return _shutdown_estimate(replace(base, estimate_status=EstimateStatus.CANCELLING), inputs, readings)
    return _normal_estimate(base, inputs, readings)

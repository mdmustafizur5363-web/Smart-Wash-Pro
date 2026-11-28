"""Pure safety decisions for the serialized virtual cycle controller."""

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Literal

from backend.app.machine.fault_injection import VirtualResource
from backend.app.machine.heating import MIN_HEATING_WATER_PERCENT, OVERHEAT_C, HeatingFault
from backend.app.machine.load_detection import MAX_LOAD_KG, assess_load
from backend.app.machine.motor import MAX_MOTOR_SPEED_RPM, MotorFault
from backend.app.machine.sensors import FeedbackMode, SensorChannel, SensorFeedback, SensorHealth
from backend.app.machine.wash_program import WashingProgram
from backend.app.machine.water_management import OVERFLOW_LEVEL, WaterFault

if TYPE_CHECKING:
    from backend.app.machine.washing_cycle import CycleFault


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
    SENSOR_MISSING = "sensor_missing"
    SENSOR_STALE = "sensor_stale"
    SENSOR_INVALID = "sensor_invalid"
    SENSOR_CONTRADICTORY = "sensor_contradictory"
    SENSOR_STUCK = "sensor_stuck"
    SENSOR_DISCONNECTED = "sensor_disconnected"
    UNSAFE_TRANSITION = "unsafe_transition"
    UNSAFE_RELEASE = "unsafe_release"
    LOCK_RELEASE_FAILED = "lock_release_failed"


class FaultSource(StrEnum):
    CYCLE = "cycle"
    WATER = "water"
    HEATER = "heater"
    MOTOR = "motor"
    SAFETY = "safety"


type FaultCode = CycleFaultCode | WaterFault | HeatingFault | MotorFault


class VirtualOperation(StrEnum):
    INLET = "inlet"
    DRAIN = "drain"
    HEAT = "heat"
    DRIVE = "drive"
    RELEASE = "door_release"


class SafetyState(StrEnum):
    CLEAR = "clear"
    INHIBITED = "inhibited"
    FAULT_LATCHED = "fault_latched"


@dataclass(frozen=True, slots=True)
class SafetyIssue:
    source: FaultSource
    code: FaultCode
    sensor: SensorChannel | None = None


@dataclass(frozen=True, slots=True)
class SafetyContext:
    operating: bool
    motion_expected: bool
    recovery_lock_required: bool = False
    heating_required: bool = False
    agitation_water_required: bool = False
    spin_water_limit_required: bool = False
    release_water_limit_required: bool = False


@dataclass(frozen=True, slots=True)
class SafetyStatus:
    state: SafetyState
    feedback: SensorFeedback
    active_hazards: tuple[SafetyIssue, ...]
    first_fault: "CycleFault | None"
    secondary_hazards: tuple[SafetyIssue, ...]
    inhibited_operations: tuple[VirtualOperation, ...]
    reset_eligible: bool
    blocked_resources: tuple[VirtualResource, ...] = ()
    mode: Literal["simulation"] = "simulation"

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


_QUALITY_CODES = {
    SensorHealth.MISSING: CycleFaultCode.SENSOR_MISSING,
    SensorHealth.STALE: CycleFaultCode.SENSOR_STALE,
    SensorHealth.INVALID: CycleFaultCode.SENSOR_INVALID,
    SensorHealth.CONTRADICTORY: CycleFaultCode.SENSOR_CONTRADICTORY,
    SensorHealth.STUCK: CycleFaultCode.SENSOR_STUCK,
    SensorHealth.DISCONNECTED: CycleFaultCode.SENSOR_DISCONNECTED,
}


def feedback_issues(feedback: SensorFeedback) -> tuple[SafetyIssue, ...]:
    return tuple(
        SafetyIssue(FaultSource.SAFETY, _QUALITY_CODES[sample.health], sample.channel)
        for sample in feedback.samples
        if sample.channel != SensorChannel.TURBIDITY and sample.health != SensorHealth.HEALTHY
    )


def _door_contradiction(feedback: SensorFeedback) -> bool:
    return (
        not feedback.readings.door_closed
        and feedback.readings.door_locked
        and feedback.sample(SensorChannel.DOOR_CLOSED).health == SensorHealth.HEALTHY
        and feedback.sample(SensorChannel.DOOR_LOCKED).health == SensorHealth.HEALTHY
    )


def evaluate_safety(
    feedback: SensorFeedback, program: WashingProgram, context: SafetyContext,
) -> tuple[SafetyIssue, ...]:
    readings = feedback.readings
    issues = list(feedback_issues(feedback))
    unavailable = {issue.sensor for issue in issues}

    def add_if(
        condition: bool,
        sensor: SensorChannel,
        code: FaultCode,
        source: FaultSource = FaultSource.CYCLE,
    ) -> None:
        if condition and sensor not in unavailable:
            # Existing operation faults keep their original source and code.
            issues.append(SafetyIssue(source, code))

    lock_required = context.operating or context.recovery_lock_required
    add_if(lock_required and not readings.door_closed, SensorChannel.DOOR_CLOSED, CycleFaultCode.DOOR_OPEN)
    add_if(lock_required and not readings.door_locked, SensorChannel.DOOR_LOCKED, CycleFaultCode.DOOR_UNLOCKED)
    add_if(readings.leakage_detected, SensorChannel.LEAKAGE, CycleFaultCode.LEAKAGE)
    add_if(readings.water_level_percent > OVERFLOW_LEVEL, SensorChannel.WATER_LEVEL, CycleFaultCode.OVERFLOW)
    add_if(readings.water_temperature_c >= OVERHEAT_C, SensorChannel.WATER_TEMPERATURE, CycleFaultCode.OVERHEAT)
    add_if(
        readings.weight_kg > MAX_LOAD_KG or (context.operating and not assess_load(readings).load_accepted),
        SensorChannel.WEIGHT, CycleFaultCode.INVALID_LOAD,
    )
    add_if(
        context.agitation_water_required
        and readings.water_level_percent < program.min_agitation_water_percent,
        SensorChannel.WATER_LEVEL, CycleFaultCode.AGITATION_WATER_LOW,
    )
    add_if(
        context.spin_water_limit_required and readings.water_level_percent > program.max_spin_water_percent,
        SensorChannel.WATER_LEVEL, CycleFaultCode.SPIN_WATER_HIGH,
    )
    add_if(
        context.release_water_limit_required
        and readings.water_level_percent > program.max_unlock_water_percent,
        SensorChannel.WATER_LEVEL, CycleFaultCode.COMPLETION_WATER_HIGH,
    )
    add_if(
        context.heating_required and readings.water_level_percent < MIN_HEATING_WATER_PERCENT,
        SensorChannel.WATER_LEVEL, HeatingFault.INSUFFICIENT_WATER, FaultSource.HEATER,
    )
    add_if(
        readings.spin_speed_rpm > MAX_MOTOR_SPEED_RPM,
        SensorChannel.DRUM_SPEED, MotorFault.OVERSPEED, FaultSource.MOTOR,
    )
    add_if(
        not context.motion_expected and 0 < readings.spin_speed_rpm <= MAX_MOTOR_SPEED_RPM,
        SensorChannel.DRUM_SPEED, MotorFault.UNEXPECTED_MOTION, FaultSource.MOTOR,
    )
    if _door_contradiction(feedback):
        issues.append(SafetyIssue(
            FaultSource.SAFETY, CycleFaultCode.SENSOR_CONTRADICTORY, SensorChannel.DOOR_LOCKED,
        ))
    return tuple(issues)


def release_issue(feedback: SensorFeedback, program: WashingProgram) -> SafetyIssue | None:
    issues = feedback_issues(feedback)
    if issues:
        return issues[0]

    readings = feedback.readings
    if _door_contradiction(feedback):
        return SafetyIssue(FaultSource.SAFETY, CycleFaultCode.SENSOR_CONTRADICTORY, SensorChannel.DOOR_LOCKED)
    if readings.weight_kg > MAX_LOAD_KG:
        return SafetyIssue(FaultSource.CYCLE, CycleFaultCode.INVALID_LOAD)
    if (
        readings.spin_speed_rpm != 0
        or readings.water_level_percent > program.max_unlock_water_percent
        or readings.water_temperature_c > program.max_unlock_temperature_c
        or readings.leakage_detected
    ):
        return SafetyIssue(FaultSource.SAFETY, CycleFaultCode.UNSAFE_RELEASE)
    if readings.door_locked and feedback.sample(SensorChannel.DOOR_LOCKED).mode == FeedbackMode.HOLD:
        return SafetyIssue(FaultSource.SAFETY, CycleFaultCode.LOCK_RELEASE_FAILED, SensorChannel.DOOR_LOCKED)
    return None


def verify_outputs(
    feedback: SensorFeedback,
    active: tuple[VirtualOperation, ...],
    permitted: tuple[VirtualOperation, ...],
) -> SafetyIssue | None:
    if len(active) > 1:
        return SafetyIssue(FaultSource.CYCLE, CycleFaultCode.INCOMPATIBLE_ACTUATORS)
    if any(operation not in permitted for operation in active):
        return SafetyIssue(FaultSource.SAFETY, CycleFaultCode.UNSAFE_TRANSITION)
    if active:
        issues = feedback_issues(feedback)
        if issues:
            return issues[0]
        if VirtualOperation.DRIVE not in active and feedback.readings.spin_speed_rpm:
            return SafetyIssue(FaultSource.MOTOR, MotorFault.UNEXPECTED_MOTION)
    return None

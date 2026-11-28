import json
from dataclasses import FrozenInstanceError, replace

import pytest

from backend.app.machine.cycle_progress import EstimateStatus
from backend.app.machine.fault_injection import (
    FaultScenario,
    ResourceFaultEvent,
    SensorFaultEvent,
    VirtualResource,
)
from backend.app.machine.heating import HeatingFault
from backend.app.machine.motor import MOTOR_RAMP_TIMEOUT_SECONDS, MotorFault
from backend.app.machine.safety import SafetyState, VirtualOperation
from backend.app.machine.sensors import (
    MAX_SAMPLE_AGE_TICKS,
    STUCK_RESPONSE_TICKS,
    FeedbackMode as Mode,
    SensorChannel as Channel,
    SensorHealth,
    VirtualSensorEngine,
)
from backend.app.machine.states import MachineState
from backend.app.machine.wash_program import WashingProgram
from backend.app.machine.washing_cycle import (
    ControlPhase,
    CycleFaultCode as Code,
    CycleOutputs,
    CycleStage,
    FaultSource as Source,
    WashingCycleEngine,
)
from backend.app.machine.water_management import FILL_TIMEOUT, WaterFault


PROGRAM = WashingProgram(
    target_temperature_c=52,
    wash_duration_seconds=3,
    rinse_count=1,
    rinse_duration_seconds=2,
    spin_duration_seconds=3,
    spin_speed_rpm=350,
    max_unlock_temperature_c=38,
    cycle_timeout_seconds=300,
)
ACTIVE_STAGES = tuple(stage for stage in CycleStage if stage not in (
    CycleStage.IDLE, CycleStage.COMPLETE,
))
TERMINAL = (MachineState.COMPLETED, MachineState.CANCELLED, MachineState.FAULT)


def make_cycle(events=None, *, program=PROGRAM, start=True, **readings):
    sensors = VirtualSensorEngine()
    sensors.update(weight_kg=5, door_closed=True, door_locked=True)
    sensors.update(**readings)
    scenario = None if events is None else FaultScenario(events)
    engine = WashingCycleEngine(sensors, fault_scenario=scenario)
    if start:
        engine.start(program)
    return sensors, engine


def reach(engine, condition, limit=300):
    for elapsed in range(limit + 1):
        status = engine.status
        if condition(status):
            return status
        assert status.state not in TERMINAL, status
        if elapsed < limit:
            engine.tick()
    pytest.fail("Controller did not reach the requested state within the test budget")


def go_to(engine, stage):
    return reach(engine, lambda item: item.stage == stage)


def first_tick_in(stage):
    _, engine = make_cycle()
    go_to(engine, stage)
    return engine.safety.feedback.tick + 1


def assert_fault(engine, source, code, stage, *, sensor=None):
    safety = engine.safety
    status = engine.status
    fault = status.fault
    assert status.state == MachineState.FAULT
    assert safety.state == SafetyState.FAULT_LATCHED
    assert safety.first_fault is fault
    assert fault.source is source
    assert fault.code is code
    assert fault.stage is stage
    assert fault.sensor is sensor
    assert fault.feedback_tick == safety.feedback.tick
    assert fault.elapsed_seconds == status.elapsed_seconds
    assert fault.simulated_elapsed_seconds == status.simulated_elapsed_seconds
    assert status.outputs == CycleOutputs()
    assert engine.progress.estimate_status == EstimateStatus.FAULTED
    assert engine.progress.estimated_remaining_cycle_seconds is None
    assert engine.progress.fault is fault
    return fault


def test_default_and_empty_fault_scenario_have_the_same_normal_cycle():
    _, normal = make_cycle()
    _, with_empty_scenario = make_cycle(())
    for _ in range(300):
        assert normal.status == with_empty_scenario.status
        assert normal.safety == with_empty_scenario.safety
        assert normal.progress == with_empty_scenario.progress
        assert len(normal.status.outputs.active_operations) <= 1
        assert all(sample.health == SensorHealth.HEALTHY for sample in normal.safety.feedback.samples)
        if normal.status.state in TERMINAL:
            break
        normal.tick()
        with_empty_scenario.tick()

    assert normal.status.state == MachineState.COMPLETED
    assert normal.safety.reset_eligible
    assert not normal.status.readings.door_locked


@pytest.mark.parametrize("stage", ACTIVE_STAGES)
@pytest.mark.parametrize("channel,code", [(Channel.DOOR_CLOSED, Code.DOOR_OPEN),
                                           (Channel.DOOR_LOCKED, Code.DOOR_UNLOCKED)])
def test_door_and_lock_injections_inhibit_all_active_stages(stage, channel, code):
    event = SensorFaultEvent(first_tick_in(stage), channel, Mode.LIVE, value=False)
    _, engine = make_cycle((event,))
    prior = go_to(engine, stage)
    engine.tick()

    fault = assert_fault(engine, Source.CYCLE, code, stage)
    assert fault.feedback_tick == event.at_tick
    assert engine.status.readings.water_level_percent == prior.readings.water_level_percent
    assert engine.status.readings.water_temperature_c == prior.readings.water_temperature_c
    assert engine.status.readings.spin_speed_rpm == prior.readings.spin_speed_rpm
    assert VirtualOperation.RELEASE in engine.safety.inhibited_operations


@pytest.mark.parametrize(
    "stage,channel,value,source,code",
    [
        (CycleStage.WASH_HEAT, Channel.WATER_LEVEL, 19, Source.HEATER, HeatingFault.INSUFFICIENT_WATER),
        (CycleStage.WASH_HEAT, Channel.WATER_TEMPERATURE, 95, Source.CYCLE, Code.OVERHEAT),
        (CycleStage.WASH_FILL, Channel.WATER_LEVEL, 81, Source.CYCLE, Code.OVERFLOW),
        (CycleStage.WASH_FILL, Channel.LEAKAGE, True, Source.CYCLE, Code.LEAKAGE),
        (CycleStage.WASH_FILL, Channel.WEIGHT, 10, Source.CYCLE, Code.INVALID_LOAD),
        (CycleStage.WASH_FILL, Channel.WEIGHT, 0, Source.CYCLE, Code.INVALID_LOAD),
        (CycleStage.SPIN, Channel.DRUM_SPEED, 1201, Source.MOTOR, MotorFault.OVERSPEED),
        (CycleStage.WASH_FILL, Channel.DRUM_SPEED, 80, Source.MOTOR, MotorFault.UNEXPECTED_MOTION),
        (CycleStage.SPIN, Channel.WATER_LEVEL, 1, Source.CYCLE, Code.SPIN_WATER_HIGH),
        (CycleStage.WASH_AGITATE, Channel.WATER_LEVEL, 19, Source.CYCLE, Code.AGITATION_WATER_LOW),
        (CycleStage.COOL_DOWN, Channel.WATER_LEVEL, 1, Source.CYCLE, Code.COMPLETION_WATER_HIGH),
    ],
)
def test_physical_invariants_use_existing_thresholds_and_native_fault_identities(
    stage, channel, value, source, code,
):
    event = SensorFaultEvent(first_tick_in(stage), channel, Mode.LIVE, value=value)
    _, engine = make_cycle((event,))
    go_to(engine, stage)
    engine.tick()
    assert_fault(engine, source, code, stage)


@pytest.mark.parametrize(
    "mode,health,code",
    [
        (Mode.MISSING, SensorHealth.MISSING, Code.SENSOR_MISSING),
        (Mode.INVALID, SensorHealth.INVALID, Code.SENSOR_INVALID),
        (Mode.CONTRADICTORY, SensorHealth.CONTRADICTORY, Code.SENSOR_CONTRADICTORY),
        (Mode.DISCONNECTED, SensorHealth.DISCONNECTED, Code.SENSOR_DISCONNECTED),
    ],
)
def test_untrusted_feedback_cannot_actuate_or_release_even_with_safe_last_value(mode, health, code):
    event = SensorFaultEvent(1, Channel.DOOR_LOCKED, mode)
    sensors, engine = make_cycle((event,))
    initial = sensors.read()
    engine.tick()
    assert_fault(engine, Source.SAFETY, code, CycleStage.WASH_FILL, sensor=Channel.DOOR_LOCKED)
    assert sensors.read() == initial and initial.door_locked
    assert engine.safety.feedback.sample(Channel.DOOR_LOCKED).health == health
    assert not engine.safety.reset_eligible
    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()


def test_untrusted_feedback_at_start_inhibits_before_fill():
    _, engine = make_cycle((SensorFaultEvent(1, Channel.WATER_LEVEL, Mode.MISSING),), start=False)
    assert engine.tick().state == MachineState.IDLE
    assert engine.safety.state == SafetyState.INHIBITED
    started = engine.start(PROGRAM)
    assert started.elapsed_seconds == 0
    assert_fault(engine, Source.SAFETY, Code.SENSOR_MISSING, CycleStage.IDLE, sensor=Channel.WATER_LEVEL)


def test_stale_feedback_boundary_and_expiry_do_not_reset_the_fault():
    duration = MAX_SAMPLE_AGE_TICKS + 1
    _, engine = make_cycle((SensorFaultEvent(1, Channel.WATER_LEVEL, Mode.STALE, duration),))
    for age in range(1, MAX_SAMPLE_AGE_TICKS + 1):
        assert engine.tick().state == MachineState.PREPARING
        sample = engine.safety.feedback.sample(Channel.WATER_LEVEL)
        assert sample.health == SensorHealth.HEALTHY
        assert sample.age_ticks == age
        assert sample.last_fresh_tick == 0

    engine.tick()
    fault = assert_fault(engine, Source.SAFETY, Code.SENSOR_STALE, CycleStage.WASH_FILL,
                         sensor=Channel.WATER_LEVEL)
    assert engine.safety.feedback.sample(Channel.WATER_LEVEL).age_ticks == duration
    engine.tick()
    recovered = engine.safety.feedback.sample(Channel.WATER_LEVEL)
    assert recovered.health == SensorHealth.HEALTHY
    assert recovered.last_fresh_tick == duration + 1 and recovered.age_ticks == 0
    assert engine.safety.first_fault is fault
    assert engine.safety.reset_eligible
    assert engine.reset().state == MachineState.IDLE
    assert engine.tick().state == MachineState.IDLE


def test_stale_gap_within_freshness_limit_recovers_without_fault():
    _, engine = make_cycle((
        SensorFaultEvent(1, Channel.WATER_LEVEL, Mode.STALE, MAX_SAMPLE_AGE_TICKS),
    ))
    for _ in range(MAX_SAMPLE_AGE_TICKS):
        assert engine.tick().readings.water_level_percent == 0
    assert engine.tick().readings.water_level_percent == 5
    assert engine.safety.feedback.sample(Channel.WATER_LEVEL).age_ticks == 0
    assert engine.status.fault is None


def test_turbidity_quality_is_observable_without_inhibiting_critical_operations():
    _, engine = make_cycle((SensorFaultEvent(1, Channel.TURBIDITY, Mode.DISCONNECTED),))
    assert engine.tick().readings.water_level_percent == 5
    assert engine.safety.feedback.sample(Channel.TURBIDITY).health == SensorHealth.DISCONNECTED
    assert engine.safety.state == SafetyState.CLEAR


def test_stable_feedback_does_not_report_stuck_without_an_expected_response():
    events = (
        SensorFaultEvent(1, Channel.WATER_LEVEL, Mode.HOLD),
        SensorFaultEvent(1, Channel.DOOR_CLOSED, Mode.HOLD),
        ResourceFaultEvent(1, VirtualResource.FLOW, duration_ticks=3),
    )
    _, engine = make_cycle(events)
    for _ in range(3):
        assert engine.tick().readings.water_level_percent == 0
        assert engine.safety.feedback.sample(Channel.WATER_LEVEL).health == SensorHealth.HEALTHY
        assert engine.safety.feedback.sample(Channel.DOOR_CLOSED).health == SensorHealth.HEALTHY

    # Flow returns, so a changed measurement is expected for the first time.
    assert engine.tick().state == MachineState.PREPARING
    assert engine.tick().state == MachineState.FAULT
    assert_fault(engine, Source.SAFETY, Code.SENSOR_STUCK, CycleStage.WASH_FILL,
                 sensor=Channel.WATER_LEVEL)
    assert engine.safety.feedback.sample(Channel.DOOR_CLOSED).health == SensorHealth.HEALTHY
    assert not engine.safety.reset_eligible


@pytest.mark.parametrize(
    "stage,channel",
    [
        (CycleStage.WASH_FILL, Channel.WATER_LEVEL),
        (CycleStage.WASH_HEAT, Channel.WATER_TEMPERATURE),
        (CycleStage.SPIN, Channel.DRUM_SPEED),
        (CycleStage.COOL_DOWN, Channel.WATER_TEMPERATURE),
    ],
)
def test_stuck_is_detected_after_two_expected_responses(stage, channel):
    event = SensorFaultEvent(first_tick_in(stage), channel, Mode.HOLD, STUCK_RESPONSE_TICKS)
    _, engine = make_cycle((event,))
    before = getattr(go_to(engine, stage).readings, channel.value)
    for _ in range(STUCK_RESPONSE_TICKS - 1):
        assert engine.tick().fault is None
        assert engine.safety.feedback.sample(channel).health == SensorHealth.HEALTHY

    engine.tick()
    fault = assert_fault(engine, Source.SAFETY, Code.SENSOR_STUCK, stage, sensor=channel)
    assert getattr(engine.status.readings, channel.value) == before
    assert engine.safety.feedback.sample(channel).health == SensorHealth.STUCK
    engine.tick()
    assert engine.safety.feedback.sample(channel).health == SensorHealth.HEALTHY
    assert engine.safety.first_fault is fault


def test_fault_priority_is_independent_of_event_order_and_keeps_secondary_hazards():
    leak = SensorFaultEvent(1, Channel.LEAKAGE, Mode.LIVE, value=True)
    unlock = SensorFaultEvent(1, Channel.DOOR_LOCKED, Mode.LIVE, value=False)
    disconnect = SensorFaultEvent(1, Channel.WATER_TEMPERATURE, Mode.DISCONNECTED)
    primary = []
    for events in ((leak, unlock, disconnect), (disconnect, unlock, leak)):
        _, engine = make_cycle(events)
        engine.tick()
        primary.append(assert_fault(engine, Source.SAFETY, Code.SENSOR_DISCONNECTED, CycleStage.WASH_FILL,
                                    sensor=Channel.WATER_TEMPERATURE))
        assert {issue.code for issue in engine.safety.secondary_hazards} >= {
            Code.DOOR_UNLOCKED, Code.LEAKAGE,
        }
    assert primary[0] == primary[1]


def test_contradictory_raw_door_pair_preserves_existing_door_open_priority():
    _, engine = make_cycle((SensorFaultEvent(1, Channel.DOOR_CLOSED, Mode.LIVE, value=False),))
    engine.tick()
    assert_fault(engine, Source.CYCLE, Code.DOOR_OPEN, CycleStage.WASH_FILL)
    assert Code.SENSOR_CONTRADICTORY in {issue.code for issue in engine.safety.secondary_hazards}
    assert not engine.safety.reset_eligible


def test_pre_tick_quality_fault_takes_precedence_over_a_due_child_timeout():
    _, engine = make_cycle((
        ResourceFaultEvent(1, VirtualResource.FLOW),
        SensorFaultEvent(FILL_TIMEOUT, Channel.DOOR_LOCKED, Mode.MISSING),
    ))
    for _ in range(FILL_TIMEOUT - 1):
        assert engine.tick().fault is None
    engine.tick()
    fault = assert_fault(engine, Source.SAFETY, Code.SENSOR_MISSING, CycleStage.WASH_FILL,
                         sensor=Channel.DOOR_LOCKED)
    assert fault.elapsed_seconds == FILL_TIMEOUT
    assert WaterFault.FILL_TIMEOUT not in {issue.code for issue in engine.safety.secondary_hazards}


def test_same_tick_child_fault_is_kept_and_post_step_stuck_is_secondary():
    _, engine = make_cycle((
        ResourceFaultEvent(1, VirtualResource.FLOW, duration_ticks=FILL_TIMEOUT - 2),
        SensorFaultEvent(FILL_TIMEOUT - 1, Channel.WATER_LEVEL, Mode.HOLD),
    ))
    for _ in range(FILL_TIMEOUT - 1):
        assert engine.tick().fault is None
    engine.tick()
    assert_fault(engine, Source.WATER, WaterFault.FILL_TIMEOUT, CycleStage.WASH_FILL)
    assert Code.SENSOR_STUCK in {issue.code for issue in engine.safety.secondary_hazards}


def test_post_step_stuck_takes_precedence_over_overall_deadline():
    program = replace(PROGRAM, cycle_timeout_seconds=STUCK_RESPONSE_TICKS)
    _, engine = make_cycle((SensorFaultEvent(1, Channel.WATER_LEVEL, Mode.HOLD),), program=program)
    for _ in range(STUCK_RESPONSE_TICKS):
        engine.tick()
    assert_fault(engine, Source.SAFETY, Code.SENSOR_STUCK, CycleStage.WASH_FILL,
                 sensor=Channel.WATER_LEVEL)


@pytest.mark.parametrize("settled", [False, True])
def test_quality_faults_preempt_pausing_and_paused_before_resume(settled):
    tick = 2 if settled else 1
    _, engine = make_cycle((SensorFaultEvent(tick, Channel.DOOR_LOCKED, Mode.MISSING),))
    engine.pause()
    if settled:
        assert engine.tick().state == MachineState.PAUSED
    engine.tick()
    fault = assert_fault(engine, Source.SAFETY, Code.SENSOR_MISSING, CycleStage.WASH_FILL,
                         sensor=Channel.DOOR_LOCKED)
    assert fault.control_phase == (ControlPhase.NONE if settled else ControlPhase.PAUSING)
    with pytest.raises(RuntimeError, match="Cannot resume"):
        engine.resume()


def test_resume_gates_new_feedback_after_a_settled_pause():
    sensors, engine = make_cycle()
    engine.pause()
    assert engine.tick().state == MachineState.PAUSED
    sensors.update(leakage_detected=True)
    status = engine.resume()
    assert status.elapsed_seconds == 0
    assert_fault(engine, Source.CYCLE, Code.LEAKAGE, CycleStage.WASH_FILL)


def start_cancel_from_spin(engine):
    go_to(engine, CycleStage.SPIN)
    for _ in range(4):
        engine.tick()
    engine.cancel()


@pytest.mark.parametrize("phase", [
    ControlPhase.CANCELLING_STOP, ControlPhase.CANCELLING_DRAIN, ControlPhase.CANCELLING_COOL,
])
def test_cancel_injection_blocks_all_shutdown_phases_without_releasing(phase):
    _, reference = make_cycle()
    start_cancel_from_spin(reference)
    reach(reference, lambda item: item.control_phase == phase)
    at_tick = reference.safety.feedback.tick + 1
    _, engine = make_cycle((SensorFaultEvent(at_tick, Channel.DOOR_LOCKED, Mode.INVALID),))
    start_cancel_from_spin(engine)
    before = reach(engine, lambda item: item.control_phase == phase)
    engine.tick()
    fault = assert_fault(engine, Source.SAFETY, Code.SENSOR_INVALID, CycleStage.SPIN,
                         sensor=Channel.DOOR_LOCKED)
    assert fault.control_phase == phase
    assert engine.status.readings == before.readings
    assert engine.status.readings.door_locked
    assert not engine.safety.reset_eligible
    assert engine.progress.estimated_shutdown_remaining_seconds is None


@pytest.mark.parametrize("cancel", [False, True])
def test_held_lock_cannot_report_successful_release(cancel):
    _, engine = make_cycle((SensorFaultEvent(1, Channel.DOOR_LOCKED, Mode.HOLD),))
    if cancel:
        engine.cancel()
    for _ in range(300):
        status = engine.tick()
        if status.state in TERMINAL:
            break
    expected_stage = CycleStage.WASH_FILL if cancel else CycleStage.COOL_DOWN
    assert_fault(engine, Source.SAFETY, Code.LOCK_RELEASE_FAILED, expected_stage,
                 sensor=Channel.DOOR_LOCKED)
    assert engine.status.readings.door_locked
    assert not engine.safety.reset_eligible


def test_disconnected_speed_preserves_residual_motion_until_valid_feedback_returns():
    nominal_tick = first_tick_in(CycleStage.SPIN)
    event = SensorFaultEvent(nominal_tick + 2, Channel.DRUM_SPEED, Mode.DISCONNECTED, duration_ticks=2)
    _, engine = make_cycle((event,))
    go_to(engine, CycleStage.SPIN)
    for _ in range(2):
        engine.tick()
    speed = engine.status.readings.spin_speed_rpm
    assert speed == 200
    engine.tick()
    fault = assert_fault(engine, Source.SAFETY, Code.SENSOR_DISCONNECTED, CycleStage.SPIN,
                         sensor=Channel.DRUM_SPEED)
    assert engine.tick().readings.spin_speed_rpm == speed
    assert not engine.safety.reset_eligible
    assert engine.tick().readings.spin_speed_rpm == speed - 50
    assert engine.safety.first_fault is fault
    assert engine.status.readings.door_locked


def test_sequential_persistent_fault_and_recovery_keep_first_fault_until_explicit_reset():
    events = (
        SensorFaultEvent(1, Channel.DOOR_LOCKED, Mode.MISSING),
        SensorFaultEvent(2, Channel.LEAKAGE, Mode.LIVE, value=True),
        SensorFaultEvent(3, Channel.DOOR_LOCKED, Mode.LIVE),
        SensorFaultEvent(4, Channel.LEAKAGE, Mode.LIVE, value=False),
    )
    _, engine = make_cycle(events)
    engine.tick()
    first = assert_fault(engine, Source.SAFETY, Code.SENSOR_MISSING, CycleStage.WASH_FILL,
                         sensor=Channel.DOOR_LOCKED)
    engine.tick()
    assert Code.LEAKAGE in {issue.code for issue in engine.safety.secondary_hazards}
    engine.tick()
    assert not engine.safety.reset_eligible
    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()
    engine.tick()
    assert engine.safety.reset_eligible
    assert engine.safety.first_fault is first
    assert engine.reset().state == MachineState.IDLE
    assert not engine.status.readings.door_locked
    assert engine.tick().state == MachineState.IDLE


@pytest.mark.parametrize(
    "requests,code",
    [
        (CycleOutputs(inlet_valve_active=True, heater_active=True), Code.INCOMPATIBLE_ACTUATORS),
        (CycleOutputs(drain_pump_active=True), Code.UNSAFE_TRANSITION),
    ],
)
def test_controller_rejects_conflicting_or_wrong_stage_virtual_requests(monkeypatch, requests, code):
    sensors, engine = make_cycle()
    monkeypatch.setattr(engine, "_native_operations", lambda: requests)
    assert engine.status.outputs == CycleOutputs()
    assert engine.progress.estimate_status == EstimateStatus.UNAVAILABLE
    assert code in {issue.code for issue in engine.safety.active_hazards}
    source = Source.CYCLE if code is Code.INCOMPATIBLE_ACTUATORS else Source.SAFETY
    before = sensors.read()
    engine.tick()
    assert_fault(engine, source, code, CycleStage.WASH_FILL)
    assert sensors.read() == before


def test_resource_blocking_obeys_legacy_timeout_and_recovery_boundary():
    # The default medium fill still takes ten work ticks after flow returns.
    event = ResourceFaultEvent(1, VirtualResource.FLOW, duration_ticks=FILL_TIMEOUT - 10)
    _, engine = make_cycle((event,))
    for _ in range(FILL_TIMEOUT - 1):
        assert engine.tick().stage == CycleStage.WASH_FILL
    assert engine.tick().stage == CycleStage.WASH_HEAT
    assert engine.status.fault is None


@pytest.mark.parametrize(
    "channel,value",
    [(Channel.WATER_LEVEL, float("nan")), (Channel.WATER_TEMPERATURE, float("inf")),
     (Channel.DRUM_SPEED, 1.5), (Channel.DOOR_LOCKED, 1), (Channel.WEIGHT, True)],
)
def test_injected_values_cannot_bypass_sensor_validation(channel, value):
    with pytest.raises(ValueError):
        SensorFaultEvent(1, channel, Mode.LIVE, value=value)


@pytest.mark.parametrize("tick,duration", [(True, 1), (0, 1), (1, False), (1, 0)])
def test_event_intervals_require_positive_integer_ticks(tick, duration):
    with pytest.raises(ValueError):
        SensorFaultEvent(tick, Channel.WATER_LEVEL, Mode.MISSING, duration)


def test_duplicate_events_on_the_same_tick_and_channel_are_rejected():
    with pytest.raises(ValueError, match="one event"):
        FaultScenario((
            SensorFaultEvent(2, Channel.WATER_LEVEL, Mode.MISSING),
            SensorFaultEvent(2, Channel.WATER_LEVEL, Mode.INVALID),
        ))


def test_safety_snapshot_is_immutable_json_safe_and_independent_of_read_frequency():
    event = SensorFaultEvent(1, Channel.WATER_LEVEL, Mode.MISSING)
    sensors, engine = make_cycle((event,))
    engine.tick()
    first = engine.safety
    progress = engine.progress
    for _ in range(64):
        assert engine.safety == first
        assert engine.progress == progress
    assert sensors.read() == first.feedback.readings
    with pytest.raises(FrozenInstanceError):
        first.reset_eligible = True
    with pytest.raises(FrozenInstanceError):
        first.feedback.samples[0].age_ticks = 99
    data = json.loads(json.dumps(first.to_dict(), allow_nan=False))
    assert data["mode"] == "simulation"
    assert data["first_fault"]["sensor"] == "water_level_percent"
    data["first_fault"]["code"] = "changed"
    assert engine.safety.first_fault.code is Code.SENSOR_MISSING


def test_controller_instances_only_apply_their_own_injection_and_ticks():
    _, faulted = make_cycle((SensorFaultEvent(1, Channel.LEAKAGE, Mode.LIVE, value=True),))
    _, healthy = make_cycle()
    before = healthy.safety
    faulted.tick()
    assert healthy.safety == before
    assert faulted.safety.feedback.tick == 1
    assert healthy.tick().readings.water_level_percent == 5
    assert healthy.safety.first_fault is None


def test_invalid_tick_arguments_do_not_advance_or_apply_a_scheduled_fault():
    _, engine = make_cycle((SensorFaultEvent(1, Channel.LEAKAGE, Mode.LIVE, value=True),))
    before = engine.safety
    with pytest.raises(ValueError, match="flow_available"):
        engine.tick(flow_available=1)
    assert engine.safety == before
    engine.tick()
    assert_fault(engine, Source.CYCLE, Code.LEAKAGE, CycleStage.WASH_FILL)

def test_safe_unlocked_fault_is_reset_eligible_without_automatic_release():
    _, engine = make_cycle((SensorFaultEvent(1, Channel.DOOR_LOCKED, Mode.LIVE, value=False),))
    engine.tick()
    assert_fault(engine, Source.CYCLE, Code.DOOR_UNLOCKED, CycleStage.WASH_FILL)
    assert engine.safety.reset_eligible
    assert VirtualOperation.RELEASE in engine.safety.inhibited_operations
    assert engine.reset().state == MachineState.IDLE


@pytest.mark.parametrize(
    "stage,channel,value",
    [
        (CycleStage.WASH_FILL, Channel.WATER_LEVEL, 49.75),
        (CycleStage.WASH_HEAT, Channel.WATER_TEMPERATURE, 51.75),
        (CycleStage.WASH_DRAIN, Channel.WATER_LEVEL, 0.25),
    ],
)
def test_held_feedback_at_the_actuator_endpoint_cannot_advance_stage(stage, channel, value):
    program = replace(PROGRAM, rinse_count=0, max_spin_water_percent=2)
    event = SensorFaultEvent(first_tick_in(stage), channel, Mode.HOLD)
    sensors, engine = make_cycle((event,), program=program)
    go_to(engine, stage)
    sensors.update(**{channel.value: value})

    waiting = engine.tick()
    assert waiting.stage == stage
    assert waiting.fault is None
    assert getattr(waiting.readings, channel.value) == value
    assert engine.safety.feedback.sample(channel).health == SensorHealth.HEALTHY
    assert engine.progress.estimated_remaining_cycle_seconds is None
    engine.tick()
    assert_fault(engine, Source.SAFETY, Code.SENSOR_STUCK, stage, sensor=channel)


def test_stale_feedback_grace_cannot_be_used_as_an_unobserved_fill_endpoint():
    event = SensorFaultEvent(1, Channel.WATER_LEVEL, Mode.STALE)
    _, engine = make_cycle((event,), water_level_percent=49.75)
    for age in range(1, MAX_SAMPLE_AGE_TICKS + 1):
        waiting = engine.tick()
        assert waiting.stage == CycleStage.WASH_FILL
        assert waiting.readings.water_level_percent == 49.75
        assert engine.safety.feedback.sample(Channel.WATER_LEVEL).age_ticks == age
        assert engine.safety.feedback.sample(Channel.WATER_LEVEL).health == SensorHealth.HEALTHY
    engine.tick()
    assert_fault(engine, Source.SAFETY, Code.SENSOR_STALE, CycleStage.WASH_FILL,
                 sensor=Channel.WATER_LEVEL)


def test_temporary_hold_at_fill_endpoint_recovers_without_a_false_stage_change():
    event = SensorFaultEvent(1, Channel.WATER_LEVEL, Mode.HOLD, duration_ticks=1)
    _, engine = make_cycle((event,), water_level_percent=49.75)
    assert engine.tick().stage == CycleStage.WASH_FILL
    assert engine.safety.feedback.sample(Channel.WATER_LEVEL).health == SensorHealth.HEALTHY
    recovered = engine.tick()
    assert recovered.stage == CycleStage.WASH_HEAT
    assert recovered.readings.water_level_percent == 50
    assert recovered.elapsed_seconds == 2
    assert recovered.fault is None


def test_held_rpm_at_ramp_endpoint_does_not_hide_native_timeout():
    fault_tick = first_tick_in(CycleStage.SPIN) + MOTOR_RAMP_TIMEOUT_SECONDS - 1
    sensors, engine = make_cycle((SensorFaultEvent(fault_tick, Channel.DRUM_SPEED, Mode.HOLD),))
    go_to(engine, CycleStage.SPIN)
    for _ in range(MOTOR_RAMP_TIMEOUT_SECONDS - 1):
        assert engine.tick(speed_change_available=False).fault is None
    sensors.update(spin_speed_rpm=PROGRAM.spin_speed_rpm - 1)
    engine.tick()
    fault = assert_fault(engine, Source.MOTOR, MotorFault.RAMP_TIMEOUT, CycleStage.SPIN)
    assert fault.feedback_tick == fault_tick
    assert engine.status.readings.spin_speed_rpm == PROGRAM.spin_speed_rpm - 1


@pytest.mark.parametrize(
    "command,phase",
    [("pause", ControlPhase.PAUSING), ("cancel", ControlPhase.CANCELLING_STOP)],
)
def test_held_low_rpm_prevents_false_standstill_during_shutdown(command, phase):
    at_tick = first_tick_in(CycleStage.WASH_AGITATE) + 1
    _, engine = make_cycle((SensorFaultEvent(at_tick, Channel.DRUM_SPEED, Mode.HOLD),))
    go_to(engine, CycleStage.WASH_AGITATE)
    assert engine.tick().readings.spin_speed_rpm == PROGRAM.wash_speed_rpm
    getattr(engine, command)()
    waiting = engine.tick()
    assert waiting.control_phase == phase
    assert waiting.readings.spin_speed_rpm == PROGRAM.wash_speed_rpm
    assert waiting.fault is None
    assert not waiting.outputs.drain_pump_active
    assert waiting.readings.door_locked
    engine.tick()
    fault = assert_fault(engine, Source.SAFETY, Code.SENSOR_STUCK, CycleStage.WASH_AGITATE,
                         sensor=Channel.DRUM_SPEED)
    assert fault.control_phase == phase


def test_persistent_live_override_cannot_be_cleared_between_ticks_to_reset():
    events = (
        SensorFaultEvent(1, Channel.LEAKAGE, Mode.LIVE, value=True),
        SensorFaultEvent(3, Channel.LEAKAGE, Mode.LIVE, value=False),
    )
    sensors, engine = make_cycle(events)
    engine.tick()
    first = assert_fault(engine, Source.CYCLE, Code.LEAKAGE, CycleStage.WASH_FILL)
    sensors.update(leakage_detected=False)
    assert sensors.read().leakage_detected
    assert not engine.safety.reset_eligible
    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()

    engine.tick()
    assert not engine.safety.reset_eligible
    engine.tick()
    assert engine.safety.reset_eligible
    assert engine.status.fault is first
    assert engine.reset().state == MachineState.IDLE


def test_persistent_scheduled_flow_block_must_recover_before_fault_reset():
    events = (
        ResourceFaultEvent(1, VirtualResource.FLOW),
        ResourceFaultEvent(FILL_TIMEOUT + 1, VirtualResource.FLOW, available=True),
    )
    _, engine = make_cycle(events)
    for _ in range(FILL_TIMEOUT):
        engine.tick()
    original = assert_fault(engine, Source.WATER, WaterFault.FILL_TIMEOUT, CycleStage.WASH_FILL)
    assert not engine.safety.reset_eligible
    with pytest.raises(RuntimeError, match="Reset requires"):
        engine.reset()

    engine.tick()
    assert engine.safety.reset_eligible
    assert engine.status.fault is original
    assert engine.reset().state == MachineState.IDLE
    assert engine.tick().state == MachineState.IDLE


def test_active_overlap_expires_without_consuming_the_underlying_persistent_fault():
    events = (
        SensorFaultEvent(1, Channel.DOOR_LOCKED, Mode.MISSING),
        SensorFaultEvent(2, Channel.DOOR_LOCKED, Mode.LIVE, duration_ticks=1),
    )
    _, engine = make_cycle(events)
    engine.tick()
    first = assert_fault(engine, Source.SAFETY, Code.SENSOR_MISSING, CycleStage.WASH_FILL,
                         sensor=Channel.DOOR_LOCKED)
    for _ in range(8):
        assert engine.safety.feedback.tick == 1
        assert engine.progress.fault is first
    engine.tick()
    assert engine.safety.feedback.sample(Channel.DOOR_LOCKED).health == SensorHealth.HEALTHY
    engine.tick()
    assert engine.safety.feedback.sample(Channel.DOOR_LOCKED).health == SensorHealth.MISSING
    assert engine.safety.first_fault is first
    assert not engine.safety.reset_eligible

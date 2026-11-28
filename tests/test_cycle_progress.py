import json
from dataclasses import FrozenInstanceError, replace
from itertools import groupby
from math import inf, nextafter, ulp

import pytest

from backend.app.machine.cycle_progress import EstimateStatus
from backend.app.machine.motor import MOTOR_RAMP_TIMEOUT_SECONDS, MOTOR_STOP_TIMEOUT_SECONDS
from backend.app.machine.sensors import VirtualSensorEngine
from backend.app.machine.states import MachineState
from backend.app.machine.wash_program import WashingProgram
from backend.app.machine.washing_cycle import (
    CANCEL_SHUTDOWN_TIMEOUT_SECONDS,
    ControlPhase,
    CycleStage,
    WashingCycleEngine,
)
from backend.app.machine.water_management import DRAIN_TIMEOUT


PROGRAM = WashingProgram(
    target_temperature_c=52,
    wash_duration_seconds=3,
    wash_speed_rpm=60,
    rinse_count=2,
    rinse_duration_seconds=2,
    rinse_speed_rpm=45,
    spin_duration_seconds=3,
    spin_speed_rpm=350,
    max_unlock_temperature_c=38,
    cycle_timeout_seconds=300,
)
TERMINAL = (MachineState.COMPLETED, MachineState.CANCELLED, MachineState.FAULT)


def make_cycle(program=PROGRAM, *, start=True, **readings):
    sensors = VirtualSensorEngine()
    sensors.update(weight_kg=5, door_closed=True, door_locked=True)
    sensors.update(**readings)
    engine = WashingCycleEngine(sensors)
    if start:
        engine.start(program)
    return sensors, engine


def reach(engine, condition, limit=300):
    for elapsed in range(limit + 1):
        snapshot = engine.progress
        if condition(snapshot):
            return snapshot
        assert snapshot.state not in TERMINAL, snapshot
        if elapsed < limit:
            engine.tick()
    pytest.fail("Expected progress state did not arrive within the test budget")


def go_to(engine, stage):
    return reach(engine, lambda snapshot: snapshot.stage == stage)


def complete(engine):
    history = [engine.progress]
    for _ in range(300):
        if history[-1].state in TERMINAL:
            return history
        engine.tick()
        history.append(engine.progress)
    pytest.fail("Normal cycle did not complete within the test budget")


def test_idle_snapshot_is_frozen_detached_and_json_serializable():
    _, engine = make_cycle(start=False)
    snapshot = engine.progress
    assert snapshot.state == MachineState.IDLE
    assert snapshot.control_phase == ControlPhase.NONE
    assert snapshot.stage == CycleStage.IDLE
    assert snapshot.estimate_status == EstimateStatus.IDLE
    assert snapshot.active_elapsed_seconds == snapshot.stage_elapsed_seconds == 0
    assert snapshot.paused_elapsed_seconds == snapshot.shutdown_elapsed_seconds == 0
    assert snapshot.current_rinse_number is None
    assert snapshot.total_rinses == snapshot.rinses_completed == 0
    assert snapshot.estimated_remaining_cycle_seconds is None
    assert snapshot.estimated_stage_remaining_seconds is None
    assert snapshot.remaining_active_safety_seconds is None
    assert snapshot.remaining_shutdown_safety_seconds is None
    assert snapshot.overall_progress_percent == 0
    with pytest.raises(FrozenInstanceError):
        snapshot.active_elapsed_seconds = 12

    payload = snapshot.to_dict()
    assert json.loads(json.dumps(payload, allow_nan=False))["state"] == "idle"
    payload["active_elapsed_seconds"] = 12
    assert engine.progress == snapshot


@pytest.mark.parametrize("weight", [2, 5, 9])
@pytest.mark.parametrize("temperature,rinses", [(52, 2), (None, 0), (None, 5)])
def test_nominal_plan_matches_each_tick_and_stage_without_disturbances(weight, temperature, rinses):
    program = replace(PROGRAM, target_temperature_c=temperature, rinse_count=rinses)
    _, engine = make_cycle(program, weight_kg=weight)
    history = complete(engine)
    finale = history[-1]
    assert finale.state == MachineState.COMPLETED
    assert finale.estimate_status == EstimateStatus.COMPLETED
    actual = finale.active_elapsed_seconds
    assert len(history) == actual + 1
    assert [p.active_elapsed_seconds for p in history] == list(range(actual + 1))
    assert [p.estimated_remaining_cycle_seconds for p in history] == list(range(actual, -1, -1))
    assert all(p.estimated_total_cycle_seconds == actual for p in history)
    assert all(p.remaining_active_safety_seconds == program.cycle_timeout_seconds - p.active_elapsed_seconds
               for p in history[:-1])
    assert finale.remaining_active_safety_seconds is None
    assert finale.overall_progress_percent == finale.stage_progress_percent == 100
    assert finale.estimated_stage_remaining_seconds == 0
    assert finale.rinses_completed == finale.total_rinses == rinses
    assert finale.current_rinse_number is None
    assert all(p.estimate_status == EstimateStatus.ESTIMATED for p in history[:-1])
    assert all(0 <= p.overall_progress_percent < 100 for p in history[:-1])
    assert all(0 <= p.stage_progress_percent < 100 for p in history[:-1])
    assert (CycleStage.WASH_HEAT in [p.stage for p in history]) is (temperature is not None)

    seen_rinses = []
    for (stage, rinse), group in groupby(history[:-1], lambda p: (p.stage, p.current_rinse_number)):
        entries = list(group)
        assert [p.stage_elapsed_seconds for p in entries] == list(range(len(entries)))
        assert [p.estimated_stage_remaining_seconds for p in entries] == list(
            range(len(entries), 0, -1)
        )
        if stage == CycleStage.RINSE_FILL:
            seen_rinses.append(rinse)
    assert seen_rinses == list(range(1, rinses + 1))
    engine.tick()
    assert engine.progress == finale


def test_repeated_read_only_access_is_deterministic_and_does_not_tick_children():
    sensors, engine = make_cycle()
    before = engine.status
    snapshot = engine.progress
    for _ in range(20):
        assert engine.progress == snapshot
        assert engine.status == before
        assert sensors.read().water_level_percent == 0
    advanced_status = engine.tick()
    advanced_progress = engine.progress
    assert advanced_status.readings.water_level_percent == 5
    assert advanced_progress.active_elapsed_seconds == before.elapsed_seconds + 1
    assert advanced_progress.estimated_remaining_cycle_seconds == (
        snapshot.estimated_remaining_cycle_seconds - 1
    )


def test_water_feedback_and_live_load_change_recalculate_without_advancing_clock():
    sensors, engine = make_cycle()
    for _ in range(4):
        engine.tick()
    before = engine.progress
    assert before.stage == CycleStage.WASH_FILL
    assert before.estimated_stage_remaining_seconds == 6
    sensors.update(water_level_percent=10, weight_kg=9)
    changed = engine.progress
    assert changed.active_elapsed_seconds == before.active_elapsed_seconds
    assert changed.estimated_stage_remaining_seconds == 8
    assert changed.estimated_remaining_cycle_seconds > before.estimated_remaining_cycle_seconds
    assert changed.overall_progress_percent < before.overall_progress_percent
    assert engine.status.water_target_percent == 50
    assert engine.status.readings.water_level_percent == 10


def test_heat_estimate_updates_when_temperature_rises_and_falls_between_reads():
    sensors, engine = make_cycle()
    initial = go_to(engine, CycleStage.WASH_HEAT)
    assert initial.estimated_stage_remaining_seconds == 14
    sensors.update(water_temperature_c=38)
    warmer = engine.progress
    assert warmer.estimated_stage_remaining_seconds == 7
    sensors.update(water_temperature_c=30)
    cooler = engine.progress
    assert cooler.estimated_stage_remaining_seconds == 11
    assert cooler.active_elapsed_seconds == warmer.active_elapsed_seconds == initial.active_elapsed_seconds


def test_already_satisfied_fill_and_heat_each_need_one_controller_tick():
    _, engine = make_cycle(water_level_percent=50, water_temperature_c=55)
    filling = engine.progress
    assert filling.estimated_stage_remaining_seconds == 1
    engine.tick(flow_available=False)
    heating = engine.progress
    assert heating.stage == CycleStage.WASH_HEAT
    assert heating.estimated_stage_remaining_seconds == 1
    engine.tick(heat_available=False)
    assert engine.progress.stage == CycleStage.WASH_AGITATE


def test_ramp_dwell_and_braking_estimates_follow_motor_feedback():
    sensors, engine = make_cycle()
    entered = go_to(engine, CycleStage.SPIN)
    assert entered.estimated_stage_remaining_seconds == 7
    engine.tick()
    ramping = engine.progress
    assert ramping.estimated_stage_remaining_seconds == 6
    sensors.update(spin_speed_rpm=600)
    drift = engine.progress
    assert drift.estimated_stage_remaining_seconds == 5
    assert drift.active_elapsed_seconds == ramping.active_elapsed_seconds
    at_stop = go_to(engine, CycleStage.SPIN_STOP)
    assert at_stop.estimated_stage_remaining_seconds == 3
    engine.tick()
    assert engine.status.readings.spin_speed_rpm == 200
    assert engine.progress.estimated_stage_remaining_seconds == 2


def test_stalled_current_operation_is_unavailable_until_readiness_returns():
    _, engine = make_cycle()
    engine.tick(flow_available=False)
    stalled = engine.progress
    assert stalled.estimate_status == EstimateStatus.UNAVAILABLE
    assert stalled.estimated_stage_remaining_seconds is None
    assert stalled.estimated_remaining_cycle_seconds is None
    assert stalled.estimated_total_cycle_seconds is None
    assert stalled.overall_progress_percent is None
    assert stalled.remaining_active_safety_seconds == PROGRAM.cycle_timeout_seconds - 1
    engine.tick()
    assert engine.progress.estimate_status == EstimateStatus.ESTIMATED
    assert engine.progress.estimated_stage_remaining_seconds == 9


def test_unavailable_future_operation_does_not_hide_a_known_current_stage():
    _, engine = make_cycle()
    go_to(engine, CycleStage.WASH_AGITATE)
    engine.tick(flow_available=False)
    snapshot = engine.progress
    assert snapshot.estimate_status == EstimateStatus.PARTIAL
    assert snapshot.estimated_stage_remaining_seconds == PROGRAM.wash_duration_seconds
    assert snapshot.stage_progress_percent > 0
    assert snapshot.estimated_remaining_cycle_seconds is None
    assert snapshot.overall_progress_percent is None


def test_unused_heater_does_not_block_a_cold_zero_rinse_estimate():
    program = replace(PROGRAM, target_temperature_c=None, rinse_count=0)
    _, engine = make_cycle(program)
    initial = engine.progress
    engine.tick(heat_available=False)
    assert engine.progress.estimate_status == EstimateStatus.ESTIMATED
    assert engine.progress.estimated_remaining_cycle_seconds == (
        initial.estimated_remaining_cycle_seconds - 1
    )


def test_active_deadline_is_independent_of_the_nominal_eta():
    _, engine = make_cycle(replace(PROGRAM, cycle_timeout_seconds=1))
    snapshot = engine.progress
    assert snapshot.estimate_status == EstimateStatus.DEADLINE_LIMITED
    assert snapshot.remaining_active_safety_seconds == 1
    assert snapshot.estimated_stage_remaining_seconds is None
    assert snapshot.estimated_remaining_cycle_seconds is None
    engine.tick()
    assert engine.progress.state == MachineState.FAULT


def test_current_stage_can_be_known_when_total_plan_exceeds_deadline():
    _, engine = make_cycle(replace(PROGRAM, cycle_timeout_seconds=11))
    p = engine.progress
    assert p.estimate_status == EstimateStatus.DEADLINE_LIMITED
    assert p.estimated_stage_remaining_seconds == 10
    assert p.estimated_remaining_cycle_seconds is None
    assert p.remaining_active_safety_seconds == 11


def test_completion_on_the_active_deadline_counts_without_premature_100_percent():
    _, reference = make_cycle()
    expected_seconds = reference.progress.estimated_remaining_cycle_seconds
    program = replace(PROGRAM, cycle_timeout_seconds=expected_seconds)
    _, engine = make_cycle(program)
    history = complete(engine)
    assert history[-2].remaining_active_safety_seconds == 1
    assert history[-2].estimated_remaining_cycle_seconds == 1
    assert history[-2].overall_progress_percent < 100
    assert history[-1].overall_progress_percent == 100
    assert history[-1].state == MachineState.COMPLETED


def test_native_ramp_deadline_can_make_forecast_unavailable_before_cycle_deadline():
    _, engine = make_cycle()
    go_to(engine, CycleStage.SPIN)
    for _ in range(MOTOR_RAMP_TIMEOUT_SECONDS - 2):
        engine.tick(speed_change_available=False)
    engine.tick()
    snapshot = engine.progress
    assert snapshot.estimate_status == EstimateStatus.DEADLINE_LIMITED
    assert snapshot.estimated_stage_remaining_seconds is None
    assert snapshot.remaining_active_safety_seconds > 1
    engine.tick()
    assert engine.progress.estimate_status == EstimateStatus.FAULTED


def test_pause_keeps_normal_estimates_frozen_and_resume_recalculates():
    sensors, engine = make_cycle()
    go_to(engine, CycleStage.WASH_HEAT)
    for _ in range(4):
        engine.tick()
    origin = engine.progress
    engine.pause()
    pending = engine.progress
    assert pending.estimate_status == EstimateStatus.FROZEN
    assert pending.estimated_shutdown_remaining_seconds == 1
    engine.tick()
    assert engine.progress.state == MachineState.PAUSED
    sensors.update(water_temperature_c=26)
    for paused_seconds in range(1, 4):
        engine.tick()
        frozen = engine.progress
        assert frozen.paused_elapsed_seconds == paused_seconds
        assert frozen.estimated_shutdown_remaining_seconds is None
        assert frozen.estimated_remaining_cycle_seconds == origin.estimated_remaining_cycle_seconds
        assert frozen.estimated_stage_remaining_seconds == origin.estimated_stage_remaining_seconds
        assert frozen.overall_progress_percent == origin.overall_progress_percent
        assert frozen.remaining_active_safety_seconds == origin.remaining_active_safety_seconds
    engine.resume()
    resumed = engine.progress
    assert resumed.estimate_status == EstimateStatus.ESTIMATED
    assert resumed.active_elapsed_seconds == origin.active_elapsed_seconds
    assert resumed.estimated_remaining_cycle_seconds > origin.estimated_remaining_cycle_seconds
    assert resumed.estimated_stage_remaining_seconds == 13


def test_pause_braking_clock_is_separate_and_resumed_motor_dwell_is_retained():
    _, engine = make_cycle()
    go_to(engine, CycleStage.SPIN)
    for _ in range(5):
        engine.tick()
    origin = engine.progress
    assert origin.estimated_stage_remaining_seconds == 2
    engine.pause()
    for remaining in (3, 2, 1):
        braking = engine.progress
        assert braking.control_phase == ControlPhase.PAUSING
        assert braking.estimated_shutdown_remaining_seconds == remaining
        assert braking.estimated_remaining_cycle_seconds == origin.estimated_remaining_cycle_seconds
        assert braking.estimated_stage_remaining_seconds == origin.estimated_stage_remaining_seconds
        assert braking.remaining_shutdown_safety_seconds == MOTOR_STOP_TIMEOUT_SECONDS - (3 - remaining)
        engine.tick()
    assert engine.progress.state == MachineState.PAUSED
    engine.resume()
    resumed = engine.progress
    assert resumed.estimated_stage_remaining_seconds == 6  # four ramp ticks and two dwell ticks
    assert resumed.active_elapsed_seconds == origin.active_elapsed_seconds
    assert resumed.estimated_shutdown_remaining_seconds is None


def test_repeated_pause_does_not_move_clock_progress_or_current_rinse():
    _, engine = make_cycle()
    initial = reach(engine, lambda p: p.current_rinse_number == 2 and p.stage == CycleStage.RINSE_FILL)
    for seconds in range(1, 4):
        engine.pause()
        engine.tick()
        engine.tick()
        held = engine.progress
        assert held.active_elapsed_seconds == initial.active_elapsed_seconds
        assert held.paused_elapsed_seconds == held.shutdown_elapsed_seconds == seconds
        assert held.current_rinse_number == 2 and held.rinses_completed == 1
        assert held.estimated_remaining_cycle_seconds == initial.estimated_remaining_cycle_seconds
        engine.resume()
        assert engine.progress.estimated_remaining_cycle_seconds == initial.estimated_remaining_cycle_seconds
        assert engine.progress.stage == initial.stage


@pytest.mark.parametrize(
    "stage,paused",
    [
        (CycleStage.WASH_FILL, False),
        (CycleStage.WASH_HEAT, True),
        (CycleStage.WASH_AGITATE, False),
        (CycleStage.RINSE_DRAIN, False),
        (CycleStage.SPIN_STOP, False),
    ],
)
def test_cancel_has_its_own_exact_nominal_countdown_and_distinct_terminal_progress(stage, paused):
    _, engine = make_cycle()
    go_to(engine, stage)
    engine.tick()
    origin = engine.progress
    if paused:
        engine.pause()
        engine.tick()
        engine.tick()
    engine.cancel()
    start = engine.progress
    assert start.estimate_status == EstimateStatus.CANCELLING
    assert start.estimated_remaining_cycle_seconds is None
    assert start.estimated_total_cycle_seconds is None
    assert start.stage == origin.stage
    assert start.current_rinse_number == origin.current_rinse_number
    assert start.overall_progress_percent == origin.overall_progress_percent
    expected = start.estimated_shutdown_remaining_seconds
    assert expected > 0
    for remaining in range(expected, 0, -1):
        p = engine.progress
        assert p.estimated_shutdown_remaining_seconds == remaining
        assert p.remaining_shutdown_safety_seconds == CANCEL_SHUTDOWN_TIMEOUT_SECONDS - (expected - remaining)
        assert 0 <= p.shutdown_progress_percent < 100
        assert p.overall_progress_percent < 100
        assert p.active_elapsed_seconds == origin.active_elapsed_seconds
        engine.tick()
    cancelled = engine.progress
    assert cancelled.state == MachineState.CANCELLED
    assert cancelled.estimate_status == EstimateStatus.CANCELLED
    assert cancelled.estimated_shutdown_remaining_seconds == 0
    assert cancelled.shutdown_progress_percent == 100
    assert cancelled.estimated_remaining_cycle_seconds is None
    assert cancelled.overall_progress_percent < 100
    assert cancelled.remaining_shutdown_safety_seconds is None
    engine.tick()
    assert engine.progress == cancelled


def test_cancellation_water_feedback_can_lengthen_shutdown_estimate():
    sensors, engine = make_cycle(water_level_percent=20)
    engine.cancel()
    reach(engine, lambda p: p.control_phase == ControlPhase.CANCELLING_COOL)
    before = engine.progress
    assert before.estimated_shutdown_remaining_seconds == 1
    sensors.update(water_level_percent=12, water_temperature_c=42)
    changed = engine.progress
    assert changed.estimated_shutdown_remaining_seconds == 5  # rearm, two drain, two cool
    assert changed.shutdown_elapsed_seconds == before.shutdown_elapsed_seconds
    assert changed.remaining_shutdown_safety_seconds == before.remaining_shutdown_safety_seconds
    engine.tick()
    assert engine.progress.estimated_shutdown_remaining_seconds == 4


def test_shutdown_status_reports_stall_and_uses_child_drain_deadline():
    _, engine = make_cycle(water_level_percent=20)
    engine.cancel()
    engine.tick()
    for _ in range(DRAIN_TIMEOUT - 2):
        engine.tick(flow_available=False)
    stalled = engine.progress
    assert stalled.estimated_shutdown_remaining_seconds is None
    assert stalled.shutdown_estimate_status == EstimateStatus.UNAVAILABLE
    assert stalled.remaining_shutdown_safety_seconds > DRAIN_TIMEOUT - 2
    engine.tick()
    assert engine.progress.estimated_shutdown_remaining_seconds == 2
    engine.tick()
    assert engine.progress.estimated_shutdown_remaining_seconds == 1
    engine.tick()
    assert engine.progress.state == MachineState.CANCELLED


def test_shutdown_deadline_is_not_a_completion_estimate():
    sensors, engine = make_cycle()
    go_to(engine, CycleStage.SPIN)
    for _ in range(4):
        engine.tick()
    sensors.update(water_temperature_c=94)
    engine.cancel()
    for _ in range(MOTOR_STOP_TIMEOUT_SECONDS - 3):
        engine.tick(speed_change_available=False)
    for _ in range(3):
        engine.tick()
    sensors.update(water_level_percent=10)
    for _ in range(DRAIN_TIMEOUT - 1):
        engine.tick(flow_available=False)
    engine.tick()
    limited = engine.progress
    assert limited.control_phase == ControlPhase.CANCELLING_COOL
    assert limited.remaining_shutdown_safety_seconds == 20
    assert limited.estimated_shutdown_remaining_seconds is None
    assert limited.shutdown_estimate_status == EstimateStatus.DEADLINE_LIMITED
    for _ in range(20):
        engine.tick()
    assert engine.progress.state == MachineState.FAULT
    assert engine.progress.estimated_remaining_cycle_seconds is None
    assert engine.progress.estimated_shutdown_remaining_seconds is None


def test_fault_progress_is_unavailable_and_serializes_the_unchanged_fault_record():
    sensors, engine = make_cycle()
    go_to(engine, CycleStage.SPIN)
    engine.tick()
    sensors.update(door_locked=False)
    inhibited = engine.progress
    assert inhibited.estimate_status == EstimateStatus.UNAVAILABLE
    engine.tick()
    failed = engine.progress
    assert failed.estimate_status == EstimateStatus.FAULTED
    assert failed.estimated_remaining_cycle_seconds is None
    assert failed.estimated_shutdown_remaining_seconds is None
    assert failed.overall_progress_percent is None
    assert failed.fault is engine.status.fault
    payload = json.loads(json.dumps(failed.to_dict(), allow_nan=False))
    assert payload["fault"]["code"] == "door_unlocked"
    assert payload["fault"]["stage"] == "spin"
    assert payload["fault"]["simulated_elapsed_seconds"] == failed.active_elapsed_seconds
    payload["fault"]["code"] = "changed"
    engine.tick()
    assert engine.progress == failed


def test_progress_instances_are_isolated_with_different_program_and_load():
    _, first = make_cycle(weight_kg=2)
    _, second = make_cycle(replace(PROGRAM, rinse_count=0), weight_kg=9)
    untouched = second.progress
    first.tick()
    first.pause()
    for _ in range(4):
        first.tick()
    assert first.progress.state == MachineState.PAUSED
    assert first.progress.total_rinses == 2
    assert first.progress.active_elapsed_seconds == 1
    assert second.progress == untouched
    assert second.progress.total_rinses == 0
    assert second.progress.estimated_stage_remaining_seconds == 13


def test_pausing_dry_heat_has_no_safe_shutdown_estimate():
    sensors, engine = make_cycle()
    active = go_to(engine, CycleStage.WASH_HEAT)
    engine.pause()
    sensors.update(water_level_percent=19)
    pausing = engine.progress
    assert pausing.estimated_remaining_cycle_seconds == active.estimated_remaining_cycle_seconds
    assert pausing.shutdown_estimate_status == EstimateStatus.UNAVAILABLE
    assert pausing.estimated_shutdown_remaining_seconds is None
    engine.tick()
    assert engine.progress.state == MachineState.FAULT


def test_nominal_thermal_eta_does_not_predict_success_with_too_little_water_to_agitate():
    program = replace(PROGRAM, min_agitation_water_percent=35)
    sensors, engine = make_cycle(program)
    go_to(engine, CycleStage.WASH_HEAT)
    sensors.update(water_level_percent=30)
    heating = engine.progress
    assert heating.estimate_status == EstimateStatus.PARTIAL
    assert heating.estimated_stage_remaining_seconds == 14
    assert heating.estimated_remaining_cycle_seconds is None
    for _ in range(14):
        engine.tick()
    assert engine.progress.state == MachineState.FAULT


def test_rinse_number_preserves_the_expired_stage_at_a_rinse_boundary():
    _, planned = make_cycle()
    drain = go_to(planned, CycleStage.RINSE_DRAIN)
    expiry = drain.active_elapsed_seconds + drain.estimated_stage_remaining_seconds
    _, engine = make_cycle(replace(PROGRAM, cycle_timeout_seconds=expiry))
    for _ in range(expiry):
        engine.tick()
    failed = engine.progress
    assert failed.state == MachineState.FAULT
    assert failed.stage == CycleStage.RINSE_DRAIN
    assert failed.rinses_completed == failed.current_rinse_number == 1
    assert failed.total_rinses == 2


def test_cancel_clock_reports_its_own_elapsed_time_after_a_previous_pause():
    _, engine = make_cycle()
    engine.pause()
    engine.tick()
    engine.tick()
    engine.resume()
    engine.tick()
    engine.cancel()
    start = engine.progress
    assert start.active_elapsed_seconds == start.paused_elapsed_seconds == 1
    assert start.shutdown_elapsed_seconds == 1
    assert start.current_shutdown_elapsed_seconds == 0
    assert start.simulated_elapsed_seconds == 3
    engine.tick()
    p = engine.progress
    assert p.current_shutdown_elapsed_seconds == 1
    assert p.shutdown_elapsed_seconds == 2
    assert p.simulated_elapsed_seconds == 4
    cancelled = reach(engine, lambda p: p.state == MachineState.CANCELLED)
    assert cancelled.current_shutdown_elapsed_seconds == cancelled.shutdown_elapsed_seconds - 1


@pytest.mark.parametrize(
    "program,initial,stage,ticks",
    [
        (
            PROGRAM, {"weight_kg": 2, "water_level_percent": nextafter(30, -inf)},
            CycleStage.WASH_FILL, 1,
        ),
        (
            replace(PROGRAM, target_temperature_c=20),
            {"water_temperature_c": nextafter(16, -inf)}, CycleStage.WASH_HEAT, 2,
        ),
        (
            replace(PROGRAM, target_temperature_c=None, max_unlock_temperature_c=nextafter(25, inf)),
            {"water_temperature_c": nextafter(57, inf)}, CycleStage.COOL_DOWN, 17,
        ),
    ],
)
def test_fractional_boundaries_match_actual_simulator_steps(program, initial, stage, ticks):
    _, engine = make_cycle(program, **initial)
    first = go_to(engine, stage)
    observed = 0
    for _ in range(ticks + 1):
        if engine.status.stage != stage:
            break
        assert engine.status.state not in TERMINAL
        engine.tick()
        observed += 1

    assert engine.status.stage != stage
    assert observed == ticks
    assert first.estimated_stage_remaining_seconds == observed


def test_cancel_cooling_estimate_matches_fractional_release_boundary():
    program = replace(PROGRAM, max_unlock_temperature_c=nextafter(25, inf))
    _, engine = make_cycle(program, water_temperature_c=nextafter(57, inf))
    engine.cancel()
    cooling = reach(engine, lambda p: p.control_phase == ControlPhase.CANCELLING_COOL)
    terminal = reach(engine, lambda p: p.state == MachineState.CANCELLED, limit=20)

    actual = terminal.shutdown_elapsed_seconds - cooling.shutdown_elapsed_seconds
    assert actual == 17
    assert cooling.estimated_shutdown_remaining_seconds == actual


def test_tiny_nonzero_drain_still_needs_available_flow():
    _, engine = make_cycle(water_level_percent=ulp(0.0))
    engine.cancel()
    engine.tick(flow_available=False)
    draining = engine.progress
    assert draining.control_phase == ControlPhase.CANCELLING_DRAIN
    assert engine.status.readings.water_level_percent > 0
    assert draining.estimated_shutdown_remaining_seconds is None
    assert draining.shutdown_estimate_status == EstimateStatus.UNAVAILABLE
    engine.tick(flow_available=False)
    assert engine.progress.control_phase == ControlPhase.CANCELLING_DRAIN


def test_tiny_positive_heat_target_still_needs_available_heat():
    program = replace(PROGRAM, target_temperature_c=ulp(0.0))
    _, engine = make_cycle(program, water_temperature_c=0)
    go_to(engine, CycleStage.WASH_HEAT)
    engine.tick(heat_available=False)
    heating = engine.progress
    assert heating.stage == CycleStage.WASH_HEAT
    assert engine.status.readings.water_temperature_c == 0
    assert heating.estimated_stage_remaining_seconds is None
    assert heating.estimated_remaining_cycle_seconds is None
    assert heating.estimate_status == EstimateStatus.UNAVAILABLE


@pytest.mark.parametrize("weight", [2, 5, 9])
@pytest.mark.parametrize(
    "rinse_count,target,unlock,durations,speeds",
    [
        (0, None, 25.5, (1, 1, 1), (1, 1, 1)),
        (1, 27, 25, (2, 3, 4), (99, 100, 149)),
        (2, 41.25, 37, (4, 1, 3), (100, 101, 150)),
        (3, 64.5, 39.25, (6, 5, 4), (101, 119, 151)),
        (4, 75, 45, (7, 2, 6), (119, 120, 600)),
        (5, 90, 25, (9, 4, 8), (120, 5, 1200)),
    ],
)
def test_varied_programs_match_every_actual_remaining_tick(weight, rinse_count, target, unlock,
                                                           durations, speeds):
    wash, rinse, spin = durations
    wash_rpm, rinse_rpm, spin_rpm = speeds
    program = replace(
        PROGRAM, target_temperature_c=target, rinse_count=rinse_count,
        wash_duration_seconds=wash, rinse_duration_seconds=rinse, spin_duration_seconds=spin,
        wash_speed_rpm=wash_rpm, rinse_speed_rpm=rinse_rpm, spin_speed_rpm=spin_rpm,
        max_unlock_temperature_c=unlock,
    )
    _, engine = make_cycle(program, weight_kg=weight)
    history = complete(engine)

    terminal = history[-1]
    assert terminal.state == MachineState.COMPLETED
    assert terminal.rinses_completed == rinse_count
    assert [item.estimated_remaining_cycle_seconds for item in history] == list(
        range(terminal.active_elapsed_seconds, -1, -1)
    )
    assert all(item.overall_progress_percent < 100 for item in history[:-1])
    assert terminal.overall_progress_percent == 100
    assert all(0 < item.estimated_stage_remaining_seconds for item in history[:-1])
    for _, stages in groupby(history[:-1], key=lambda item: (item.stage, item.current_rinse_number)):
        stage = list(stages)
        assert [item.estimated_stage_remaining_seconds for item in stage] == list(
            range(len(stage), 0, -1)
        )


def test_high_read_count_keeps_one_coherent_snapshot_through_pausing():
    sensors, engine = make_cycle()
    go_to(engine, CycleStage.SPIN)
    for _ in range(4):
        engine.tick()
    engine.pause()
    before = engine.status
    readings = sensors.read()
    progress = engine.progress

    for _ in range(1024):
        assert engine.progress == progress
    assert engine.status == before
    assert sensors.read() == readings
    assert json.dumps(engine.progress.to_dict(), allow_nan=False)
    engine.tick()
    assert engine.status.readings.spin_speed_rpm == readings.spin_speed_rpm - 150
    assert engine.progress.estimated_shutdown_remaining_seconds == (
        progress.estimated_shutdown_remaining_seconds - 1
    )

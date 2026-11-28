import pytest

from backend.app.machine.states import (
    MachineState as S,
    MachineEvent as E,
)

from backend.app.machine.state_machine import (
    WashingMachineStateMachine,
    InvalidTransitionError,
    transition,
)


VALID_TRANSITIONS = {
    (S.IDLE, E.START): S.PREPARING,
    (S.IDLE, E.FAULT): S.FAULT,
    (S.PREPARING, E.READY): S.RUNNING,
    (S.PREPARING, E.PAUSE_PREPARATION): S.PAUSED,
    (S.PREPARING, E.CANCEL): S.CANCELLED,
    (S.PREPARING, E.FAULT): S.FAULT,
    (S.RUNNING, E.PAUSE): S.PAUSED,
    (S.RUNNING, E.COMPLETE): S.COMPLETED,
    (S.RUNNING, E.CANCEL): S.CANCELLED,
    (S.RUNNING, E.FAULT): S.FAULT,
    (S.PAUSED, E.RESUME): S.RUNNING,
    (S.PAUSED, E.RESUME_PREPARATION): S.PREPARING,
    (S.PAUSED, E.CANCEL): S.CANCELLED,
    (S.PAUSED, E.FAULT): S.FAULT,
    (S.COMPLETED, E.RESET): S.IDLE,
    (S.CANCELLED, E.RESET): S.IDLE,
    (S.FAULT, E.RESET): S.IDLE,
}


@pytest.mark.parametrize("state", list(S))
@pytest.mark.parametrize("event", list(E))
def test_all_transitions(state, event):
    expected = VALID_TRANSITIONS.get((state, event))

    if expected is None:
        with pytest.raises(InvalidTransitionError):
            transition(state, event)
    else:
        assert transition(state, event) == expected


def test_complete_lifecycle():
    machine = WashingMachineStateMachine()

    assert machine.state == S.IDLE
    assert machine.dispatch(E.START) == S.PREPARING
    assert machine.dispatch(E.READY) == S.RUNNING
    assert machine.dispatch(E.PAUSE) == S.PAUSED
    assert machine.dispatch(E.RESUME) == S.RUNNING
    assert machine.dispatch(E.COMPLETE) == S.COMPLETED
    assert machine.dispatch(E.RESET) == S.IDLE


def test_invalid_event_preserves_state():
    machine = WashingMachineStateMachine()

    with pytest.raises(InvalidTransitionError):
        machine.dispatch(E.PAUSE)

    assert machine.state == S.IDLE

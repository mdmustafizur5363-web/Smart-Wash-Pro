from backend.app.machine.states import (
    MachineState,
    MachineEvent,
)


class InvalidTransitionError(ValueError):
    def __init__(self, state, event):
        self.state = state
        self.event = event

        super().__init__(
            f"Event '{event.value}' is not allowed "
            f"in state '{state.value}'"
        )


TRANSITIONS = {
    MachineState.IDLE: {
        MachineEvent.START: MachineState.PREPARING,
        MachineEvent.FAULT: MachineState.FAULT,
    },

    MachineState.PREPARING: {
        MachineEvent.READY: MachineState.RUNNING,
        MachineEvent.PAUSE_PREPARATION: MachineState.PAUSED,
        MachineEvent.CANCEL: MachineState.CANCELLED,
        MachineEvent.FAULT: MachineState.FAULT,
    },

    MachineState.RUNNING: {
        MachineEvent.PAUSE: MachineState.PAUSED,
        MachineEvent.COMPLETE: MachineState.COMPLETED,
        MachineEvent.CANCEL: MachineState.CANCELLED,
        MachineEvent.FAULT: MachineState.FAULT,
    },

    MachineState.PAUSED: {
        MachineEvent.RESUME: MachineState.RUNNING,
        MachineEvent.RESUME_PREPARATION: MachineState.PREPARING,
        MachineEvent.CANCEL: MachineState.CANCELLED,
        MachineEvent.FAULT: MachineState.FAULT,
    },

    MachineState.COMPLETED: {
        MachineEvent.RESET: MachineState.IDLE,
    },

    MachineState.CANCELLED: {
        MachineEvent.RESET: MachineState.IDLE,
    },

    MachineState.FAULT: {
        MachineEvent.RESET: MachineState.IDLE,
    },
}


def transition(
    state: MachineState,
    event: MachineEvent,
) -> MachineState:
    next_state = TRANSITIONS.get(state, {}).get(event)

    if next_state is None:
        raise InvalidTransitionError(state, event)

    return next_state


class WashingMachineStateMachine:
    def __init__(self):
        self._state = MachineState.IDLE

    @property
    def state(self) -> MachineState:
        return self._state

    def dispatch(
        self,
        event: MachineEvent,
    ) -> MachineState:
        self._state = transition(
            self._state,
            event,
        )

        return self._state

    def allowed_events(self) -> tuple[MachineEvent, ...]:
        return tuple(
            TRANSITIONS.get(self._state, {})
        )

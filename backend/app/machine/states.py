from enum import StrEnum


class MachineState(StrEnum):
    IDLE = "idle"
    PREPARING = "preparing"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAULT = "fault"


class MachineEvent(StrEnum):
    START = "start"
    READY = "ready"
    PAUSE = "pause"
    PAUSE_PREPARATION = "pause_preparation"
    RESUME = "resume"
    RESUME_PREPARATION = "resume_preparation"
    COMPLETE = "complete"
    CANCEL = "cancel"
    FAULT = "fault"
    RESET = "reset"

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
    RESUME = "resume"
    COMPLETE = "complete"
    CANCEL = "cancel"
    FAULT = "fault"
    RESET = "reset"

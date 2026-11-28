"""Serialized, simulation-only application boundary for the washing controller."""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.exceptions import AppError
from backend.app.machine.cycle_progress import CycleProgress
from backend.app.machine.load_detection import LoadAssessment, LoadCategory, assess_load
from backend.app.machine.safety import SafetyStatus
from backend.app.machine.sensors import VirtualSensorEngine
from backend.app.machine.states import MachineState
from backend.app.machine.wash_program import WashingProgram
from backend.app.machine.washing_cycle import (
    CANCEL_SHUTDOWN_TIMEOUT_SECONDS,
    CycleCommand,
    CycleStatus,
    WashingCycleEngine,
)
from backend.app.wash_sessions.recorder import RecordedWashingCycle
from backend.app.wash_sessions.worker import SessionPersistenceWorker


@dataclass(frozen=True, slots=True)
class ProgramOption:
    id: str
    name: str
    program: WashingProgram


PROGRAMS = MappingProxyType({
    option.id: option for option in (
        ProgramOption("quick-cold", "Quick Cold", WashingProgram(
            target_temperature_c=None, wash_duration_seconds=20, rinse_count=1,
            rinse_duration_seconds=12, spin_duration_seconds=15, spin_speed_rpm=500,
        )),
        ProgramOption("daily", "Daily 40 °C", WashingProgram()),
        ProgramOption("delicates", "Delicates 30 °C", WashingProgram(
            target_temperature_c=30, wash_duration_seconds=80, wash_speed_rpm=35,
            rinse_count=2, rinse_duration_seconds=30, rinse_speed_rpm=35,
            spin_duration_seconds=35, spin_speed_rpm=400,
        )),
    )
})


class SetupAction(StrEnum):
    SELECT_PROGRAM = "select_program"
    SET_LOAD = "set_load"


class CommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    command_id: UUID
    generation: UUID
    revision: Annotated[int, Field(strict=True, ge=0)]


class SelectProgram(CommandRequest):
    action: Literal[SetupAction.SELECT_PROGRAM]
    program_id: Annotated[str, Field(strict=True, min_length=1, max_length=32)]


class SetLoad(CommandRequest):
    action: Literal[SetupAction.SET_LOAD]
    weight_kg: Annotated[float, Field(strict=True, ge=0, le=20, allow_inf_nan=False)]


class ControlCommand(CommandRequest):
    action: Literal[
        CycleCommand.START, CycleCommand.PAUSE, CycleCommand.RESUME,
        CycleCommand.CANCEL, CycleCommand.RESET,
    ]


SimulationCommand = Annotated[
    SelectProgram | SetLoad | ControlCommand, Field(discriminator="action"),
]


@dataclass(frozen=True, slots=True)
class StartBlocker:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class SimulationSnapshot:
    generation: UUID
    revision: int
    command_revision: int
    accepting_commands: bool
    selected_program: ProgramOption | None
    load_confirmed: bool
    load: LoadAssessment
    allowed_commands: tuple[SetupAction | CycleCommand, ...]
    session_id: UUID | None
    cycle: CycleStatus
    progress: CycleProgress
    safety: SafetyStatus
    start_blocker: StartBlocker | None
    mode: Literal["simulation"] = "simulation"
    hardware_connected: Literal[False] = False


@dataclass(frozen=True, slots=True)
class CommandReceipt:
    command_id: UUID
    generation: UUID
    revision: int
    state: MachineState


_FINISHED = (MachineState.IDLE, MachineState.COMPLETED, MachineState.CANCELLED, MachineState.FAULT)


class SimulationRuntime:
    """One controller. Mutation and publication share a lock with no I/O inside it."""

    def __init__(
        self,
        worker: SessionPersistenceWorker,
        *,
        controller: WashingCycleEngine | None = None,
        sensors: VirtualSensorEngine | None = None,
        receipt_capacity: int = 128,
    ) -> None:
        if type(receipt_capacity) is not int or receipt_capacity < 1:
            raise ValueError("Receipt capacity must be a positive integer")
        if controller is not None and sensors is None:
            raise ValueError("Supply the controller's virtual sensors with an injected controller")
        self._fixture_door = sensors is None
        self._sensors = sensors if sensors is not None else VirtualSensorEngine()
        if self._fixture_door:
            self._sensors.update(door_closed=True)
        self._cycle = RecordedWashingCycle(controller or WashingCycleEngine(self._sensors), worker)
        self._lock = asyncio.Lock()
        self._generation = uuid4()
        self._accepting = True
        self._revision = 0
        self._command_revision = 0
        self._selected: ProgramOption | None = None
        self._load_confirmed = False
        self._capacity = receipt_capacity
        self._receipts: OrderedDict[UUID, tuple[SimulationCommand, CommandReceipt]] = OrderedDict()
        self._snapshot = self._capture()

    @property
    def snapshot(self) -> SimulationSnapshot:
        return self._snapshot

    def _start_blocker(self, cycle: CycleStatus, safety: SafetyStatus, load: LoadAssessment) -> StartBlocker | None:
        readings = cycle.readings
        if not self._accepting:
            return StartBlocker("SIMULATION_STOPPED", "Wait for the simulation to become ready.")
        if CycleCommand.START not in cycle.allowed_commands:
            return StartBlocker("WASH_NOT_IDLE", "Finish or reset the current wash before starting another one.")
        if self._selected is None:
            return StartBlocker("PROGRAM_REQUIRED", "Choose a washing program before starting.")
        if not self._load_confirmed:
            return StartBlocker("LOAD_UNCONFIRMED", "Apply the laundry weight before starting.")
        if not load.load_accepted:
            if load.category == LoadCategory.EMPTY:
                return StartBlocker("LOAD_EMPTY", "Enter a laundry weight greater than zero.")
            return StartBlocker("LOAD_OVERLOAD", f"Reduce the laundry weight to {load.capacity_kg:g} kg or less.")
        if not readings.door_closed:
            return StartBlocker("DOOR_OPEN", "Start blocked because the simulated door is open.")
        if not readings.door_locked:
            return StartBlocker("DOOR_LOCK_UNCONFIRMED", "Start blocked because the simulated door lock is not confirmed.")
        if safety.active_hazards:
            return StartBlocker("SAFETY_INTERLOCK", "Start blocked by a safety interlock. Check Diagnostics.")
        return None

    def _capture(self) -> SimulationSnapshot:
        cycle = self._cycle.status
        safety = self._cycle.safety
        load = assess_load(cycle.readings)
        start_blocker = self._start_blocker(cycle, safety, load)
        available: list[SetupAction | CycleCommand] = []
        if self._accepting:
            if cycle.state == MachineState.IDLE:
                available.extend((SetupAction.SELECT_PROGRAM, SetupAction.SET_LOAD))
            available.extend(
                command for command in cycle.allowed_commands
                if (command != CycleCommand.START or start_blocker is None)
                and (command != CycleCommand.RESET or safety.reset_eligible)
            )
        return SimulationSnapshot(
            self._generation, self._revision, self._command_revision, self._accepting,
            self._selected, self._load_confirmed, load, tuple(available), self._cycle.session_id,
            cycle, self._cycle.progress, safety, start_blocker,
        )

    def _publish(self, *, command: bool = False) -> SimulationSnapshot:
        self._revision += 1
        if command:
            self._command_revision = self._revision
        self._snapshot = self._capture()
        return self._snapshot

    def _check_generation(self, generation: UUID) -> None:
        if generation != self._generation:
            raise AppError("STALE_GENERATION", "Refresh the simulation after a backend restart", 409)

    def receipt(self, command_id: UUID, generation: UUID) -> CommandReceipt:
        self._check_generation(generation)
        retained = self._receipts.get(command_id)
        if retained is None:
            raise AppError("RECEIPT_UNAVAILABLE", "No retained receipt for this command", 404)
        return retained[1]

    async def execute(self, request: SimulationCommand) -> CommandReceipt:
        async with self._lock:
            self._check_generation(request.generation)
            retained = self._receipts.get(request.command_id)
            if retained is not None:
                if request != retained[0]:
                    raise AppError("COMMAND_CONFLICT", "Command ID already used for another request", 409)
                return retained[1]
            if not self._accepting:
                raise AppError("SIMULATION_STOPPED", "Simulation is shutting down", 503)
            if not self._command_revision <= request.revision <= self._revision:
                raise AppError("STALE_SNAPSHOT", "Refresh the simulation before issuing a command", 409)

            status = self._capture()
            if request.action not in status.allowed_commands:
                if request.action == CycleCommand.START and status.start_blocker is not None:
                    raise AppError("COMMAND_UNAVAILABLE", status.start_blocker.message, 409)
                raise AppError("COMMAND_UNAVAILABLE", "Command is unavailable in the current simulation state", 409)
            self._apply(request, status)
            snapshot = self._publish(command=True)
            receipt = CommandReceipt(request.command_id, self._generation, snapshot.revision, snapshot.cycle.state)
            self._receipts[request.command_id] = (request, receipt)
            if len(self._receipts) > self._capacity:
                self._receipts.popitem(last=False)
            return receipt

    def _apply(self, request: SimulationCommand, status: SimulationSnapshot) -> None:
        if isinstance(request, SelectProgram):
            option = PROGRAMS.get(request.program_id)
            if option is None:
                raise AppError("PROGRAM_NOT_FOUND", "Unknown washing program", 404)
            self._selected = option
        elif isinstance(request, SetLoad):
            readings = self._sensors.update(weight_kg=request.weight_kg)
            self._load_confirmed = readings.weight_kg == request.weight_kg
            if self._fixture_door and readings.door_closed:
                # The normal idle fixture simulates lock confirmation on its own channel.
                self._sensors.update(door_locked=self._load_confirmed and assess_load(readings).load_accepted)
        else:
            handlers = {
                CycleCommand.PAUSE: self._cycle.pause,
                CycleCommand.RESUME: self._cycle.resume,
                CycleCommand.CANCEL: self._cycle.cancel,
                CycleCommand.RESET: self._cycle.reset,
            }
            try:
                if request.action == CycleCommand.START:
                    assert status.selected_program is not None
                    self._cycle.start(status.selected_program.program)
                else:
                    handlers[request.action]()
                    if request.action == CycleCommand.RESET:
                        self._load_confirmed = False
            except (RuntimeError, ValueError) as error:
                raise AppError("COMMAND_REJECTED", str(error), 409) from error

    async def tick(self) -> SimulationSnapshot:
        async with self._lock:
            if self._accepting:
                self._cycle.tick()
                return self._publish()
            return self._snapshot

    async def run_clock(self) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 1
        try:
            while self._accepting:
                await asyncio.sleep(max(0, deadline - loop.time()))
                await self.tick()
                deadline += 1
                if deadline < loop.time():
                    deadline = loop.time() + 1
        except Exception:
            await self.shutdown()
            raise

    async def shutdown(self) -> SimulationSnapshot:
        """Stop admission and settle the native cancellation with bounded virtual ticks."""
        async with self._lock:
            if not self._accepting:
                return self._snapshot
            self._accepting = False
            try:
                if CycleCommand.CANCEL in self._cycle.status.allowed_commands:
                    self._cycle.cancel()
                for _ in range(CANCEL_SHUTDOWN_TIMEOUT_SECONDS + 1):
                    status = self._cycle.status
                    if status.state in _FINISHED and status.readings.spin_speed_rpm == 0:
                        break
                    self._cycle.tick()
            finally:
                self._publish()
            return self._snapshot

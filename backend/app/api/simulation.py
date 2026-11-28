"""Loopback-only controls and read models for the simulation kiosk."""

from dataclasses import asdict
from ipaddress import ip_address
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.exc import SQLAlchemyError

from backend.app.core.exceptions import AppError
from backend.app.services.simulation import (
    CUSTOM_WASH_LIMITS, CommandReceipt, PROGRAMS, ProgramOption, SimulationCommand,
)
from backend.app.services.simulation_lifecycle import RunningSimulation
from backend.app.wash_sessions.domain import MAX_SQLITE_INTEGER, SessionStatus
from backend.app.wash_sessions.repository import MAX_PAGE_SIZE


def _is_loopback(address: str) -> bool:
    try:
        return ip_address(address).is_loopback
    except ValueError:
        return False


async def require_loopback(request: Request) -> None:
    host = request.url.hostname or ""
    if request.client is None or not _is_loopback(request.client.host) or not (
        host == "localhost" or _is_loopback(host)
    ):
        raise AppError("LOOPBACK_REQUIRED", "Simulation controls are only available locally", 403)
    origin = request.headers.get("origin")
    if origin is not None and origin != f"{request.url.scheme}://{request.url.netloc}":
        raise AppError("ORIGIN_REJECTED", "Use the kiosk's own origin for simulation requests", 403)


async def running_simulation(request: Request) -> RunningSimulation:
    running = getattr(request.app.state, "simulation", None)
    if running is None:
        raise AppError("SIMULATION_UNAVAILABLE", "Simulation has not initialized", 503)
    return running


router = APIRouter(
    prefix="/api/v1/simulation",
    tags=["Simulation"],
    dependencies=[Depends(require_loopback)],
)
Runtime = Annotated[RunningSimulation, Depends(running_simulation)]


@router.get("/programs")
async def programs() -> tuple[ProgramOption, ...]:
    return tuple(PROGRAMS.values())


@router.get("/custom-wash/limits")
async def custom_wash_limits() -> dict[str, tuple[float, float]]:
    return dict(CUSTOM_WASH_LIMITS)


@router.get("/status")
async def status(running: Runtime) -> dict[str, object]:
    return asdict(running.runtime.snapshot)


@router.post("/commands")
async def execute(command: SimulationCommand, running: Runtime) -> CommandReceipt:
    return await running.runtime.execute(command)


@router.get("/commands/{command_id}")
async def receipt(command_id: UUID, generation: UUID, running: Runtime) -> CommandReceipt:
    return running.runtime.receipt(command_id, generation)


@router.get("/persistence")
async def persistence(running: Runtime) -> dict[str, object]:
    return running.worker.health.to_dict()


@router.get("/history")
async def history(
    running: Runtime,
    status: SessionStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 25,
    offset: Annotated[int, Query(ge=0, le=MAX_SQLITE_INTEGER)] = 0,
) -> dict[str, object]:
    try:
        records = await running.history.list_sessions(status=status, limit=limit, offset=offset)
    except (SQLAlchemyError, OSError) as error:
        raise AppError("HISTORY_UNAVAILABLE", "Washing history is unavailable", 503) from error
    return {"items": [item.to_dict() for item in records], "limit": limit, "offset": offset}


@router.get("/history/{session_id}")
async def session_detail(session_id: UUID, running: Runtime) -> dict[str, object]:
    try:
        record = await running.history.get_session(session_id)
    except (SQLAlchemyError, OSError) as error:
        raise AppError("HISTORY_UNAVAILABLE", "Washing history is unavailable", 503) from error
    if record is None:
        raise AppError("SESSION_NOT_FOUND", "Washing session not found", 404)
    return record.to_dict()

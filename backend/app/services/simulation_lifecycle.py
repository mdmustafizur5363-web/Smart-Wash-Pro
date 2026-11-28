"""Own the simulation and persistence worker for one FastAPI lifespan."""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from backend.app.services.simulation import SimulationRuntime
from backend.app.wash_sessions.models import initialize_session_schema
from backend.app.wash_sessions.repository import WashingSessionRepository
from backend.app.wash_sessions.worker import SessionPersistenceWorker


@dataclass(frozen=True, slots=True)
class RunningSimulation:
    runtime: SimulationRuntime
    worker: SessionPersistenceWorker
    history: WashingSessionRepository


@contextmanager
def _exclusive_database_owner(bind: AsyncEngine) -> Iterator[None]:
    # The Raspberry Pi service is POSIX. All workers beside this database must
    # share the same lock inode, so the file remains after the descriptor closes.
    import fcntl

    database = bind.url.database
    if bind.dialect.name != "sqlite" or database in (None, "", ":memory:") or (
        bind.url.query.get("mode") == "memory" or bind.url.query.get("uri") is not None
    ):
        raise RuntimeError("Simulation ownership requires a file-backed SQLite database")
    lock = Path(database).resolve().with_name(Path(database).resolve().name + ".simulation.lock")
    with lock.open("a+b") as owner:
        try:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("A simulation runtime already owns this database. Use one worker.") from error
        yield


@asynccontextmanager
async def launch_simulation(
    bind: AsyncEngine,
    *,
    auto_tick: bool = True,
    make_runtime: Callable[[SessionPersistenceWorker], SimulationRuntime] = SimulationRuntime,
) -> AsyncIterator[RunningSimulation]:
    with _exclusive_database_owner(bind):
        worker: SessionPersistenceWorker | None = None
        runtime: SimulationRuntime | None = None
        clock: asyncio.Task[None] | None = None
        try:
            history = WashingSessionRepository(async_sessionmaker(bind, expire_on_commit=False))
            try:
                await initialize_session_schema(bind)
                while await history.reconcile_interrupted():
                    pass
            except SQLAlchemyError as error:
                raise RuntimeError("Could not initialize simulation persistence") from error
            worker = SessionPersistenceWorker(history)
            runtime = make_runtime(worker)
            worker.start()
            if auto_tick:
                clock = asyncio.create_task(runtime.run_clock())
            yield RunningSimulation(runtime, worker, history)
        finally:
            await _finish_shutdown(bind, clock, runtime, worker)


async def _finish_shutdown(
    bind: AsyncEngine,
    clock: asyncio.Task[None] | None,
    runtime: SimulationRuntime | None,
    worker: SessionPersistenceWorker | None,
) -> None:
    cleanup = asyncio.create_task(_shutdown(bind, clock, runtime, worker))
    cancelled = False
    # Keep ownership until cleanup finishes, even if the lifespan waiter is cancelled.
    while not cleanup.done():
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            cancelled = True
    cleanup.result()
    if cancelled:
        raise asyncio.CancelledError


async def _shutdown(
    bind: AsyncEngine,
    clock: asyncio.Task[None] | None,
    runtime: SimulationRuntime | None,
    worker: SessionPersistenceWorker | None,
) -> None:
    if clock is not None:
        clock.cancel()
    try:
        if clock is not None:
            with suppress(asyncio.CancelledError):
                await clock
    finally:
        try:
            if runtime is not None:
                await runtime.shutdown()
        finally:
            try:
                if worker is not None:
                    await worker.close()
            finally:
                await bind.dispose()

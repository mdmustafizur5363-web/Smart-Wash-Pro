from datetime import datetime, timezone

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from sqlalchemy.exc import SQLAlchemyError

from backend.app.core.database import (
    check_database,
    engine,
)

from backend.app.api.hardware import router as hardware_router
from backend.app.api.simulation import router as simulation_router
from backend.app.api.shutdown import router as shutdown_router
from backend.app.core.exceptions import register_exception_handlers
from backend.app.core.config import settings
from backend.app.services.simulation_lifecycle import launch_simulation
from backend.app.services.shutdown import HANDOFF_SOCKET, ShutdownCoordinator
from backend.app.services.system_health import get_system_health
from scripts.shutdown_credential import load_credential


REPLAY_RUNTIME = HANDOFF_SOCKET.parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with launch_simulation(engine) as running:
        app.state.simulation = running
        credential = load_credential()
        coordinator = ShutdownCoordinator(running, check_database) if credential else None
        app.state.kiosk_shutdown_credential = credential
        app.state.kiosk_replay_directory = REPLAY_RUNTIME
        app.state.system_shutdown = coordinator
        try:
            yield
        finally:
            if coordinator is not None:
                await coordinator.close()
            del app.state.simulation
            del app.state.kiosk_shutdown_credential
            del app.state.kiosk_replay_directory
            del app.state.system_shutdown


app = FastAPI(
    lifespan=lifespan,
    title=f"{settings.app_name} API",
    description="AI Vision and Voice Washing Machine System",
    version=settings.app_version,
    debug=settings.debug,
)


@app.get("/", tags=["General"])
async def root():
    return {
        "project": settings.app_name,
        "edition": settings.app_edition,
        "version": settings.app_version,
        "status": "running",
        "mode": settings.environment,
        "hardware_connected": False,
    }


@app.get("/api/v1/health", tags=["System"])
async def health():
    return {
        "status": "healthy",
        "service": "smart-wash-pro-backend",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/v1/system/health", tags=["System"])
def system_health():
    return get_system_health()


@app.get("/api/v1/system/info", tags=["System"])
async def system_info():
    return {
        "app_name": settings.app_name,
        "version": settings.app_version,
        "environment": settings.environment,
        "language": settings.default_language,
        "timezone": settings.timezone,
        "hardware_mode": settings.hardware_mode,
        "features": {
            "ai_enabled": settings.ai_enabled,
            "camera_enabled": settings.camera_enabled,
            "voice_enabled": settings.voice_enabled,
            "auto_dosing_enabled": settings.auto_dosing_enabled,
        },
    }


@app.get("/api/v1/machine/info", tags=["Machine"])
async def machine_info():
    return {
        "brand": "VISION",
        "model": "FLT-90",
        "item_code": "874501",
        "washing_capacity_kg": 9,
        "motor_type": "BLDC",
        "drive_type": "Belt Drive",
        "rated_power_w": 1900,
        "rated_voltage": "220-240V AC",
        "thermal_drying": False,
        "control_mode": "simulation_only",
        "hardware_connected": False,
        "protocol_verified": False,
    }


@app.get("/api/v1/database/health", tags=["Database"])
async def database_health():
    try:
        return await check_database()
    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Database unavailable",
        )


app.include_router(hardware_router)
app.include_router(simulation_router)
app.include_router(shutdown_router)


register_exception_handlers(app)


# Smart Wash Pro Touchscreen Integration
from pathlib import Path
from fastapi.staticfiles import StaticFiles

TOUCHSCREEN_DIST = (
    Path(__file__).resolve().parents[2]
    / "touchscreen"
    / "dist"
)

if (TOUCHSCREEN_DIST / "index.html").is_file():
    app.mount(
        "/touchscreen",
        StaticFiles(
            directory=str(TOUCHSCREEN_DIST),
            html=True,
        ),
        name="touchscreen",
    )

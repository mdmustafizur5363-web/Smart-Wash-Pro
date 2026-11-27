from fastapi import APIRouter

from backend.app.hardware.base import MachineStatus
from backend.app.hardware.manager import hardware


router = APIRouter(
    prefix="/api/v1/hardware",
    tags=["Hardware"],
)


@router.get("/status", response_model=MachineStatus)
async def hardware_status():
    return await hardware.get_status()

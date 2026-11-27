from abc import ABC, abstractmethod
from typing import Literal

from pydantic import BaseModel


class MachineStatus(BaseModel):
    adapter: str
    mode: Literal["simulation", "physical"]
    hardware_connected: bool
    state: str

    door_locked: bool | None = None
    motor_running: bool | None = None
    heater_active: bool | None = None
    water_inlet_active: bool | None = None
    drain_pump_active: bool | None = None

    weight_kg: float | None = None
    water_temperature_c: float | None = None
    water_level_percent: float | None = None
    spin_speed_rpm: int | None = None
    turbidity_value: float | None = None
    remaining_time_seconds: int | None = None

    error_code: str | None = None


class HardwareInterface(ABC):

    @abstractmethod
    async def get_status(self) -> MachineStatus:
        raise NotImplementedError

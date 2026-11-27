from backend.app.core.config import settings
from backend.app.hardware.base import HardwareInterface
from backend.app.hardware.simulated import SimulatedHardware


def create_hardware() -> HardwareInterface:
    if settings.hardware_mode == "simulation":
        return SimulatedHardware()

    raise RuntimeError(
        "Physical hardware integration is not verified."
    )


hardware = create_hardware()

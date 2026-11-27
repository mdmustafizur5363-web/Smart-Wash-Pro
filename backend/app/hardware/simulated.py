from backend.app.hardware.base import (
    HardwareInterface,
    MachineStatus,
)


class SimulatedHardware(HardwareInterface):

    async def get_status(self) -> MachineStatus:
        return MachineStatus(
            adapter="virtual_washing_machine",
            mode="simulation",
            hardware_connected=False,
            state="idle",
            door_locked=False,
            motor_running=False,
            heater_active=False,
            water_inlet_active=False,
            drain_pump_active=False,
        )

# Phase 03.1 ESP32-S3 Isolated Low-Voltage Bench Foundation

**Status:** Plan for owner review. No firmware installation, flashing, USB attachment to the production Pi, sensor wiring, or application integration has been performed for this plan. Phase 02 is conditionally signed off. Production stays in simulation mode.

## Inventory and Identity Record

| Item | Status and what to record before execution |
| --- | --- |
| Raspberry Pi 5 8 GB | Production host. OS reports Raspberry Pi 5 Model B Rev 1.0. Record bench-host OS version and hardware separately if using a spare Pi. Keep the production host unchanged unless explicitly approved for a supervised USB observation. |
| Development workstation | Prefer the existing Windows workstation for toolchain and build isolation. Record OS version, board USB interface support and selected ESP-IDF release. Use a separate Linux/Pi bench process for later transport observation. |
| ESP32-S3 development board | **Visually identified 2026-11-30 from owner photographs (front, rear, module):** PCB ESP32-S3-DevKitC-1 **V1.1**, module **ESP32-S3-WROOM-1** (integrated PCB antenna), onboard addressable RGB LED on **GPIO38** (the V1.1 assignment; V1.0 used GPIO48), two Micro-USB connectors labelled **UART** (CP2102N bridge, previously enumerated as `10c4:ea60`) and **USB** (native ESP32-S3 USB), BOOT and RESET buttons. The module shield reads `MCN8R8`, visually identifying the N8R8 variant. Electrical and runtime verification are pending. Keep the conservative smoke and N8R8 configurations separate. |
| USB data cable | One known-good, data-capable cable matched to the identified port. Start with one connection only. Label native USB and USB-to-UART bridge ports separately if the board provides both. |
| Bench support | Dry, nonconductive surface, suitable enclosure or standoffs, ESD precautions, and an optional data-pass-through USB current meter. No external bench power or GPIO jumpers for the first USB-only test. |
| Load sensing | 10 kg load cell and HX711 module are planned for later calibration. Record exact load-cell and breakout revisions, manufacturer wiring documentation and reference masses. Keep disconnected during 03.1. |
| Distance sensing | VL53L1X breakout planned. Record actual breakout SKU and schematic, power and I2C compatibility and reference targets. Keep disconnected during 03.1. |
| Turbidity sensing | Exact probe and conditioning module SKU still required. Record datasheet, output type and voltage limits before selecting any interface. Keep the probe, liquids and module off the electronics bench during 03.1. |

Board reference: [Espressif DevKitC-1 guide](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32s3/esp32-s3-devkitc-1/user_guide_v1.0.html). Identify the actual PCB revision before following its port or power documentation.

## Safety Boundary

- Use only an approved USB low-voltage source for the isolated controller board. Verify connector identity first. Avoid simultaneous supply paths and keep unused headers unconnected. Treat USB data/power as a shared electrical path between bench devices, not as isolation from external circuitry.
- Keep the entire bench physically disconnected from the VISION FLT-90 cabinet wiring, OEM controller, mains, motor, heater, pump, door lock and all other physical actuators. Do not change safety interlocks or existing service configuration. Electrical isolation from the washer is achieved by making no connection to it in this phase.
- Stop on a board/port mismatch, damaged hardware or cable, abnormal heat, repeated USB detach, unexpected current behavior, or an attempt to select a production device. Disconnect the USB bench cable, record the observation, and review before retrying.
- Confirm the production API continues to report `mode=simulation` and `hardware_connected=false`. Bench observation must not create production sessions, send actuator commands or use the live database for testing.

## Proposed Firmware Environment

1. Establish a separate bench workspace after approval. Pin an Espressif-supported ESP-IDF release and exact source revision after checking the identified board and host compatibility. Record the IDF, compiler, Python, CMake and Ninja versions and the `esp32s3` target. Use the supported tools in that workspace and leave the Pi production virtual environment intact.
2. Build the BRAVION smoke and N8R8 configurations and record the effective settings, logs and output SHA-256. See the [A2 build record](PHASE_03_1_CHECKPOINT_A2.md). Review flash and PSRAM settings against the confirmed module guide before selecting a device for any flash operation. Avoid automatic selection of a serial port.
3. Flashing and serial monitoring that can reset the board require the owner-approved hardware run. Before that approval, prepare version pins, a port identity checklist, a safe stop procedure, and offline protocol fixtures only. Do not install development dependencies on the live Pi as part of this plan.

References: [ESP-IDF setup](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/get-started/index.html) and [Espressif serial connection](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/get-started/establish-serial-connection.html).

## USB and Pi Communication Plan

1. After separate approval, enumerate the USB device on the workstation before opening a port. Record intervention-free attach/detach behavior, vendor/product IDs, interface type, and OS port designation. Access the intended port by its identified device instance. Do not guess a generic COM or tty number. Keep board serial numbers in the private inventory.
2. For a later, supervised Pi-side check, prefer a spare Pi or separate low-voltage bench. Use a stable `/dev/serial/by-id/` path when available, otherwise corroborate physical USB path, VID/PID and board identity. Verify least-privilege serial access before opening the port. Port open can assert reset/boot control lines on some bridges, so confirm monitor settings and defer opening until approved. Do not replace the production systemd unit or grant broad device permissions.
3. Begin with read-only identification and log reception by the host. A later telemetry adapter may use a versioned, size-bounded frame with board ID, monotonic sequence and sample age. Test unplug/reconnect, corrupt or oversized frames, wrong board/version, and missing or stale heartbeat offline first. Treat invalid or stale data as unavailable. Never substitute it for a safety interlock or expose bench telemetry to production controls.

## Bench Test Gates

| Gate | Evidence needed | Pass condition |
| --- | --- | --- |
| Unpowered identity | Order code, PCB/module markings, connector photos, revision-matched schematic and inventory | Exact board and intended USB interface identified; washer and sensors remain disconnected. |
| Toolchain and build-only | Pinned tool versions, clean build log and image SHA-256 | A separate `esp32s3` build succeeds without touching a serial device or production packages. |
| USB enumeration | Before/after device list, VID/PID, interface and stable association | Exactly the intended bench board appears and detaches cleanly; no production service changes. |
| Approved smoke flash and log | Confirmed flash approval, selected device identity, artifact digest and serial log | The intended board alone boots the approved minimal image and reports the expected identifier. |
| Disconnect and compatibility | Offline parser fixtures and supervised USB disconnect observation, where approved | Host marks the link unavailable on loss, reconnect is detected, production remains idle in simulation and no actuator path exists. |

Proposed exit evidence is a reviewed inventory, toolchain lock, build hash, USB identification log and signed bench checklist. Each hardware gate is pending. Sensor wiring and calibration, telemetry integration with Smart Wash Pro, and any work on the washing machine are outside Phase 03.1.

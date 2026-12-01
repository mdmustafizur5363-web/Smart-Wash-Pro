# Phase 03.1 Checkpoint A - ESP32-S3 Hardware Identification and Firmware Foundation

Status: A1 visual identification is recorded in the hardware inventory. A2 build-only acceptance, A3 Windows USB enumeration, A4 non-writing chip identification, and the separately authorized first N8R8 flash and runtime acceptance passed.

Prerequisite closed: BRAVION Touchscreen Shutdown is committed (`46658c9`) and pushed, physically accepted, release-backed up (`release-20261130T024110Z-56a8…`, Windows copy verified) and cleaned up. Final health check passed 15/15 at 2026-11-30T02:47Z.

## Gate A1 - Unpowered identity (owner)

Record the following before any cable is connected:

- the board manufacturer, exact order code and PCB revision;
- the module marking (WROOM-1 versus WROOM-1U, N8R8);
- the USB connector labels, whether native USB or UART bridge;
- the bridge chip, CP2102N as reported earlier;
- front and back photos, kept in the private inventory;
- the revision-matched schematic.

Keep sensors, the load cell, HX711, VL53L1X and the turbidity probe unconnected.

## Gate A2 - Build-only toolchain (Windows workstation)

- Pin one Espressif-supported ESP-IDF release and its exact revision for the `esp32s3` target.
- Record the IDF, compiler, Python, CMake and Ninja versions.
- Build the BRAVION minimal smoke and N8R8 configurations and record both build logs and image SHA-256 values. See the [A2 build record](PHASE_03_1_CHECKPOINT_A2.md).
- Do not touch a serial device and do not install anything on the production Pi.

## Gates A3 and A4 - Windows bench

The [A3 and A4 record](PHASE_03_1_CHECKPOINT_A3_A4.md) covers Windows Plug and Play enumeration and the owner-approved ROM bootloader identification. The [first firmware flash procedure](PHASE_03_1_FIRST_FIRMWARE_FLASH.md) records the selected N8R8 image and runtime PSRAM acceptance checks.

## Not in this checkpoint

Sensor wiring, telemetry integration and any washer or actuator connection remain separately gated. A4 approved serial access and reset for read-only identification. A subsequent owner approval covered the private backup, first flash and UART runtime verification.

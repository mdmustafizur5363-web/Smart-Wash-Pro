# BRAVION ESP32-S3 Bench Firmware Foundation

Phase 03.1 build-only foundation for the ESP32-S3-DevKitC-1 V1.1 (ESP32-S3-WROOM-1).

- ESP-IDF v6.1.1 targets `esp32s3`. The application reports its version, chip model and revision, core count, physical flash size, configured flash size and reset reason over the default UART console. The N8R8 build also reports PSRAM initialization and size.
- The console emits `BRAVION_HB v=1 seq=… uptime_ms=… heap_free=…` every five seconds. The application has no sensor, washer, actuator, GPIO output, radio or flash-write logic.
- Smoke uses 2 MiB DIO flash at 80 MHz and disables PSRAM. N8R8 uses 8 MiB DIO flash at 80 MHz and octal PSRAM at 40 MHz. Both use the default single-factory-app partition table.

From the Windows workspace root, run the build-only script in a new PowerShell process:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\firmware\bench-tools\build_bench_firmware.ps1
```

The script uses the existing isolated toolchain under `C:\BRAVION-Dev\esp` and prints the path to a new timestamped directory under `C:\BRAVION-Dev\build`. Use `-OutputRoot` to select another writable parent. Each run records both configurations, their native exit codes, build logs, partition tables, offline image metadata and hashes. See the [Checkpoint A2 build record](../../docs/PHASE_03_1_CHECKPOINT_A2.md).

Flashing, monitoring and any port access each require separate owner approval.

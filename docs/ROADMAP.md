# Development Roadmap

- [x] Phase 01 - Project Foundation
- [ ] Phase 02 - Core Backend and Touchscreen UI
- [ ] Phase 03 - ESP32 and Sensor Integration
- [ ] Phase 04 - Bengali and English Voice Assistant
- [ ] Phase 05 - AI Vision and Garment Recognition
- [ ] Phase 06 - Smart Wardrobe Database
- [ ] Phase 07 - Intelligent Wash Decision Engine
- [ ] Phase 08 - VISION FLT-90 Integration
- [ ] Phase 09 - Automatic Dosing System
- [ ] Phase 10 - Android Mobile Application
- [ ] Phase 11 - Analytics and Maintenance
- [ ] Phase 12 - Optimization and Final Testing

## Phase 02 Closure Gates

- [x] Simulator, backend and physical touchscreen functional acceptance
- [x] Production SQLite write persistence and history preservation
- [x] Optional NVMe-only boot, missing-card rejection and reinsertion recovery
- [x] Manual daily, weekly and release backup creation and isolated recovery
- [x] Persistent timer deployment and calendar validation
- [x] First actual scheduled daily backup acceptance (2026-11-30 03:00 Asia/Dhaka)
- [ ] First actual scheduled weekly backup acceptance (pending 2026-12-04 04:00 Asia/Dhaka)
- [x] Touchscreen system shutdown feature: deployment, physical shutdown and boot recovery accepted (2026-11-30)
- [ ] Owner review, final Git checkpoint and independent release backup refresh

## Phase 03 Bench Gates

- [x] Phase 03.1 isolated ESP32-S3 identification, build-only acceptance, private factory backup, first N8R8 flash, and first-boot acceptance. Owner reviewed the checkpoint and the verified release has a J: copy.
- [x] Phase 03.2 pre-transfer Windows checks, Pi read-only baseline, isolated heartbeat reader, and 14 offline tests on Windows and Pi.
- [x] Phase 03.2 owner-supervised USB transfer and post-attachment read-only enumeration.
- [x] Phase 03.2 separately authorized passive UART capture at 115200, at least 12 consecutive heartbeats, clean closure and production health.
- [x] Phase 03.2 live owner-assisted stale heartbeat, RESET/restart and USB disconnect/reconnect acceptance.
- [x] Phase 03.2 final owner acceptance of the UART bench and production isolation.
- [x] Phase 03.3 owner-accepted Windows protocol v2, verified release on J:, and Pi offline staging.
- [x] Phase 03.3 read-only Pi USB acceptance after owner transfer.
- [x] Phase 03.3 separately authorized live Pi v2 passive, RESET stale, restart recovery and USB disconnect/reconnect acceptance (2026-12-01, run 3), with a verified release on J:.
- [ ] Phase 03.4 HX711 and load-cell bench, planning only ([plan](PHASE_03_4_HX711_LOAD_CELL_PLAN.md)). Nothing is connected.

See the [Phase 03.1 release](PHASE_03_1_FIRST_FIRMWARE_FLASH.md#preserved-firmware-release), [Phase 03.2 UART bench](PHASE_03_2_UART_BENCH.md), [Phase 03.3 v2 Pi acceptance](PHASE_03_3_PI_V2_ACCEPTANCE.md), and [source synchronization plan](PHASE_03_SOURCE_SYNC_PLAN.md).

## Maintenance Backlog (not started)

- [ ] Raspberry Pi 5 RTC backup battery for reliable offline timekeeping
- [ ] Persistent journald with bounded storage usage, so previous-boot logs survive restarts
- [ ] Owner-approved cleanup of the synthetic tty2 diagnostic credential and obsolete temporary runtime artifacts

Retention deletion remains deferred pending separate approval. Recovery image restoration to a spare physical card has not been tested. See [Phase 02 closure review](PROGRESS.md#phase-02-closure-review). Phase 03 begins only after owner approval and is limited initially to an isolated low-voltage sensor bench with no washer actuator control.

## Development Rules

1. Complete one sub-phase at a time.
2. Test every implemented feature.
3. Fix errors before starting the next phase.
4. Document hardware and software changes.
5. Commit verified development milestones.
6. Obtain approval before advancing phases.
7. Use simulated hardware before real integration.
8. Preserve all original safety protections.

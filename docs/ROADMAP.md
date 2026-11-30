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

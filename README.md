# Smart Wash Pro

## AI Vision & Voice Edition

An offline-first intelligent washing machine modernization
project based on the VISION FLT-90 9kg front-load washer.

## Hardware Platform

- VISION FLT-90 9kg Washing Machine
- Raspberry Pi 5 8GB
- ESP32-S3 N8R8
- 7-inch Capacitive Touchscreen
- Raspberry Pi Camera
- USB Microphone
- MAX98357A Audio Amplifier
- VL53L1X Distance Sensor
- 10kg Load Cell + HX711
- Turbidity Sensor

## Planned Features

- AI Garment Recognition
- Fabric Color Detection
- Care Label OCR
- Interactive Camera Guidance
- Bengali and English Voice Assistant
- Smart Wardrobe Management
- Automatic Weight Detection
- Intelligent Wash Recommendation
- Automatic Detergent and Softener Dosing
- Real-time Washing Status
- Mobile Application
- Usage Analytics
- Smart Maintenance
- Offline-first AI Processing

## Proposed Technology Stack

- Python and FastAPI
- React and TypeScript
- PyTorch and ONNX Runtime
- OpenCV
- Whisper.cpp
- SQLite
- ESP-IDF and C/C++
- Kotlin and Jetpack Compose
- REST API and WebSocket
- Linux systemd

## Safety

The original washing machine controller and factory
safety mechanisms must remain functional.

Machine communication requires electrical isolation
and protocol verification before integration.

Development begins with simulated hardware.

## Development Status

Phase 01 - Project Foundation: Complete

Phase 02 - Core Backend and Touchscreen UI:
Implementation, physical touchscreen acceptance, and manual backup recovery are verified.
First scheduled daily and weekly executions and owner sign-off are pending.

### Verified Features

- Complete virtual washing cycle engine
- Preset and custom washing programs
- Automatic and manual water targets
- Live sensor readings and cycle progress
- Start, pause, resume and cancel controls
- Central virtual safety supervision
- Persistent SQLite washing history
- Physical touchscreen kiosk operation
- Automatic backend and kiosk startup

### Engineering Verification - 2026-11-30 (Asia/Dhaka)

- Backend regression: 753 passed, including 39 backup engine tests, with one existing warning
- Frontend regression: 18 passed
- Basic touchscreen acceptance: 8/8 passed
- Custom Wash acceptance: 16/16 passed
- TypeScript and ESLint: passed
- SQLite integrity: passed
- NVMe migration: successful
- NVMe-only boot with optional backup mount, missing-card protection, and card reinsertion: passed
- Production persistence and manual backup restore: passed
- Daily and weekly timers: enabled and validated; actual scheduled execution pending

### Current Infrastructure

- Raspberry Pi 5 8GB
- KIOXIA 256GB NVMe SSD
- Original 64GB microSD repurposed as dedicated ext4 backup storage at `/mnt/bravion-backup`
- Verified original bootable microSD image preserved on the Pi and independently on Windows
- Raspberry Pi OS Lite 64-bit
- Python 3.13.5
- FastAPI and React TypeScript
- SQLite asynchronous persistence
- Local API: 127.0.0.1:8080

### Backup and Recovery

Daily SQLite snapshots are scheduled for 03:00 and weekly project backups for Friday 04:00 in `Asia/Dhaka`. Both timers are persistent. Production retention is dry-run only. See the [backup engine and restore runbook](docs/BRAVION_BACKUP_ENGINE.md), [optional-mount acceptance](docs/BRAVION_OPTIONAL_MOUNT_ACCEPTANCE.md), and [Phase 02 closure review](docs/PROGRESS.md#phase-02-closure-review).

### Next Phase

Phase 03 - ESP32 and Sensor Integration

Requires completion of the outstanding Phase 02 acceptance items, a verified final checkpoint, and explicit owner approval.

### Current Limitations

All machine control remains simulation-only.
Physical hardware integration is unverified.
AI, camera, voice and dosing remain planned.
Full thermal drying remains a research objective.

# Smart Wash Pro - Core Backend Foundation

## Version
0.1.0

## Platform
- Raspberry Pi 5 (8GB)
- Raspberry Pi OS Lite 64-bit
- Python 3.13
- FastAPI
- SQLAlchemy Async
- SQLite
- Systemd

## Implemented Features
- Central application configuration
- System health monitoring
- Asynchronous database connection
- Hardware abstraction layer
- Simulated hardware adapter
- Central exception handling
- Automated backend testing
- Permanent background service
- Automatic startup after reboot

## API Endpoints

| Method | Endpoint |
|--------|----------|
| GET | / |
| GET | /api/v1/health |
| GET | /api/v1/system/info |
| GET | /api/v1/system/health |
| GET | /api/v1/machine/info |
| GET | /api/v1/database/health |
| GET | /api/v1/hardware/status |

## API Documentation
- Swagger: /docs
- OpenAPI: /openapi.json

## Service Management

Start:
sudo systemctl start smart-wash-pro

Stop:
sudo systemctl stop smart-wash-pro

Restart:
sudo systemctl restart smart-wash-pro

Status:
systemctl status smart-wash-pro

Logs:
sudo journalctl -u smart-wash-pro -f

## Verification
- Automated tests: 15/15 passed
- Database connection: passed
- Automatic boot startup: passed
- Hardware interface: simulation only

## Known Limitations
- Physical hardware integration is unverified.
- Full washing cycle simulation is pending.
- Database feature tables are pending.
- API authentication is pending.
- Custom OpenAPI error schemas are pending.
- Test dependency deprecation warnings remain.
- Automatic crash recovery is configured but untested.
- AI, camera and voice modules are not implemented.

## Safety
- API binds to localhost.
- Physical machine control is disabled.
- Original machine safety systems must be preserved.
- Electrical isolation and protocol verification
  are required before physical hardware integration.

## Updated Engineering Status - 2026-11-29

The preceding foundation verification and limitations
describe the original backend checkpoint.

Current verified implementation:

- Complete virtual washing cycle engine
- Central virtual safety supervision
- Deterministic fault injection
- Simulation runtime API
- Preset and custom washing programs
- Asynchronous washing session persistence
- Persistent session history
- Physical touchscreen integration
- Automatic startup from NVMe SSD

### Current Verification

- Backend regression: 714 passed
- Frontend regression: 18 passed
- Database integrity: passed
- Persistence health: healthy
- Basic touchscreen acceptance: 8/8 passed
- Custom Wash acceptance: 16/16 passed
- Backend listener: 127.0.0.1:8080
- Hardware connected: false
- Hardware mode: simulation

### Remaining Limitations

- Physical hardware integration is unverified.
- API authentication for remote access is pending.
- AI, camera and voice remain unimplemented.
- Existing dependency warnings remain.
- Physical actuator control requires independent
  engineering and safety verification.

## Phase 02 Closure Verification - 2026-11-30 (Asia/Dhaka)

- Final backend regression used a disposable SQLite database and passed 753 tests, including 39 backup engine tests, with one existing Starlette/httpx warning. The pytest-asyncio configuration deprecation notice also remains. Frontend regression passed 18 tests, TypeScript and ESLint passed, and systemd templates validated on version 257.
- Live persistence was verified with one Quick Cold engineering session. The history API returned `completed` for `f0173fa7-ce1c-40f4-87ba-aeb3dbf97ec4`; counts rose from 6 sessions and 234 events to 7 sessions and 257 events, with 2 custom-wash records unchanged. The worker reached `database_available=true` after the write and drained without loss or errors. A later reboot reset that process-local flag to `null` until another application write. SQLite connectivity, integrity and foreign keys passed after reboot.
- Backend and kiosk start automatically from NVMe even when the optional backup card is absent. The backup service rejects the missing mount before starting the engine. Restoring the card brings the mount and backup service back. The verified manual recovery snapshot contains all seven sessions, the engineering session, and its 23 events.
- Daily 03:00 and Friday 04:00 `Asia/Dhaka` timers are enabled. Scheduled execution acceptance is pending, and production retention remains dry-run. See [backup and restore](BRAVION_BACKUP_ENGINE.md) and [timer acceptance](BRAVION_BACKUP_TIMER_ACCEPTANCE.md).

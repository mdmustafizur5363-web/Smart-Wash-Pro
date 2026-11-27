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

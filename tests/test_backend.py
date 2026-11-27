import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from backend.app.main import app
from backend.app import main
from backend.app.core.exceptions import (
    AppError,
    register_exception_handlers,
)


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_root(client):
    response = client.get("/")
    assert response.status_code == 200

    data = response.json()
    assert data["project"] == "Smart Wash Pro"
    assert data["hardware_connected"] is False


def test_health(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_system_info(client):
    response = client.get("/api/v1/system/info")
    assert response.status_code == 200

    data = response.json()
    assert data["hardware_mode"] == "simulation"


def test_system_health(client):
    response = client.get("/api/v1/system/health")
    assert response.status_code == 200

    data = response.json()

    for key in ("cpu", "memory", "storage", "power"):
        assert key in data

    assert 0 <= data["cpu"]["usage_percent"] <= 100
    assert data["memory"]["total_gib"] > 0


def test_machine_info(client):
    response = client.get("/api/v1/machine/info")
    assert response.status_code == 200

    data = response.json()
    assert data["model"] == "FLT-90"
    assert data["washing_capacity_kg"] == 9
    assert data["hardware_connected"] is False
    assert data["protocol_verified"] is False


def test_database_health(client):
    response = client.get("/api/v1/database/health")
    assert response.status_code == 200

    data = response.json()
    assert data["status"] == "connected"
    assert data["database"] == "SQLite"
    assert data["async_enabled"] is True
    assert data["foreign_keys_enabled"] is True


def test_hardware_status(client):
    response = client.get("/api/v1/hardware/status")
    assert response.status_code == 200

    data = response.json()
    assert data["mode"] == "simulation"
    assert data["hardware_connected"] is False
    assert data["state"] == "idle"
    assert data["motor_running"] is False
    assert data["heater_active"] is False


def test_not_found(client):
    response = client.get("/api/v1/invalid-route")
    assert response.status_code == 404

    data = response.json()
    assert data["success"] is False
    assert data["error"]["code"] == "NOT_FOUND"


def test_method_not_allowed(client):
    response = client.post("/api/v1/health")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == (
        "METHOD_NOT_ALLOWED"
    )


def test_database_failure(client, monkeypatch):
    async def unavailable():
        raise SQLAlchemyError("Simulated database failure")

    monkeypatch.setattr(
        main,
        "check_database",
        unavailable,
    )

    response = client.get("/api/v1/database/health")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == (
        "SERVICE_UNAVAILABLE"
    )


def test_validation_error():
    test_app = FastAPI()
    register_exception_handlers(test_app)

    @test_app.get("/test")
    async def route(value: int):
        return {"value": value}

    with TestClient(test_app) as client:
        response = client.get("/test?value=invalid")

        assert response.status_code == 422
        assert response.json()["error"]["code"] == (
            "VALIDATION_ERROR"
        )


def test_custom_app_error():
    test_app = FastAPI()
    register_exception_handlers(test_app)

    @test_app.get("/test")
    async def route():
        raise AppError(
            "MACHINE_BUSY",
            "Machine is busy",
            409,
        )

    with TestClient(test_app) as client:
        response = client.get("/test")

        assert response.status_code == 409
        assert response.json()["error"]["code"] == (
            "MACHINE_BUSY"
        )


def test_internal_server_error():
    test_app = FastAPI(debug=False)
    register_exception_handlers(test_app)

    @test_app.get("/test")
    async def route():
        raise RuntimeError("Private internal information")

    with TestClient(
        test_app,
        raise_server_exceptions=False,
    ) as client:
        response = client.get("/test")

        assert response.status_code == 500
        assert response.json()["error"]["code"] == (
            "INTERNAL_SERVER_ERROR"
        )
        assert "Private internal information" not in response.text


def test_openapi_schema(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200

    paths = response.json()["paths"]

    expected_paths = [
        "/",
        "/api/v1/health",
        "/api/v1/system/info",
        "/api/v1/system/health",
        "/api/v1/machine/info",
        "/api/v1/database/health",
        "/api/v1/hardware/status",
    ]

    for path in expected_paths:
        assert path in paths


def test_swagger_docs(client):
    response = client.get("/docs")
    assert response.status_code == 200

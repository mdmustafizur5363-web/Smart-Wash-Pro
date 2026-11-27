from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    app_name: str = "Smart Wash Pro"
    app_version: str = "0.1.0"
    app_edition: str = "AI Vision & Voice"

    environment: Literal["development", "production"] = "development"
    debug: bool = False

    api_host: str = "127.0.0.1"
    api_port: int = 8080

    default_language: Literal["bn", "en"] = "bn"
    timezone: str = "Asia/Dhaka"

    hardware_mode: Literal["simulation"] = "simulation"

    database_url: str = (
        f"sqlite+aiosqlite:///{PROJECT_ROOT / 'data/smart_wash_pro.db'}"
    )

    esp32_port: str = "auto"
    esp32_baudrate: int = 115200

    ai_enabled: bool = False
    camera_enabled: bool = False
    voice_enabled: bool = False
    auto_dosing_enabled: bool = False

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()

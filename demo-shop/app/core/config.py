"""Centralised Pydantic configuration for the independent Demo Shop service."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote_plus

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ALLOWED_ENVIRONMENTS = {
    "local",
    "demo",
    "test",
    "development",
    "staging",
    "production",
}
FAULT_ELIGIBLE_ENVIRONMENTS = {"local", "demo", "test"}
ALLOWED_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
_ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class DemoShopSettings(BaseSettings):
    """Settings loaded strictly from environment variables for Demo Shop."""

    model_config = SettingsConfigDict(
        env_file=(".env", str(_ROOT_ENV_FILE)),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    DEMO_SHOP_APP_NAME: str = "Project Sentinel Demo Shop"
    DEMO_SHOP_APP_VERSION: str = "0.1.0"
    ENVIRONMENT: str = "local"
    LOG_LEVEL: str = "INFO"
    DEMO_SHOP_PORT: int = Field(default=8001, ge=1, le=65535)
    PORT: int | None = Field(default=None, ge=1, le=65535)
    RENDER: bool = False

    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173"]
    )
    CORS_ORIGIN_REGEX: str | None = None

    # Demo Shop connects ONLY as demo_shop_app to demo_shop.
    DEMO_SHOP_DB_HOST: str | None = None
    DEMO_SHOP_DB_PORT: int = Field(default=5432, ge=1, le=65535)
    DEMO_SHOP_DB_USER: str | None = None
    DEMO_SHOP_DB_PASSWORD: str | None = None
    DEMO_SHOP_DB_NAME: str = "demo_shop"
    DEMO_SHOP_DATABASE_URL: str | None = None

    DB_POOL_SIZE: int = Field(default=5, ge=1, le=50)
    DB_MAX_OVERFLOW: int = Field(default=5, ge=0, le=50)
    DB_POOL_TIMEOUT: int = Field(default=5, ge=1, le=60)
    DB_CONNECT_TIMEOUT: int = Field(default=2, ge=1, le=30)

    # Failure injection safety controls
    FAULT_INJECTION_ENABLED: bool = False
    FAULT_MAX_DURATION_SECONDS: int = Field(default=600, ge=10, le=3600)
    FAULT_DEFAULT_DURATION_SECONDS: int = Field(default=300, ge=10, le=3600)
    FAULT_MAX_LATENCY_SECONDS: float = Field(default=5.0, ge=0.2, le=30.0)

    # Health and telemetry thresholds
    HEALTH_DB_DEGRADED_MS: float = Field(default=1000.0, ge=1.0)
    SLOW_REQUEST_THRESHOLD_MS: float = Field(default=1000.0, ge=1.0)

    @field_validator("DEMO_SHOP_APP_NAME", "DEMO_SHOP_APP_VERSION", "DEMO_SHOP_DB_NAME")
    @classmethod
    def validate_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Configuration string must not be empty.")
        return cleaned

    @field_validator("ENVIRONMENT")
    @classmethod
    def validate_environment(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in ALLOWED_ENVIRONMENTS:
            allowed = ", ".join(sorted(ALLOWED_ENVIRONMENTS))
            raise ValueError(f"ENVIRONMENT must be one of: {allowed}. Got '{value}'.")
        return normalized

    @field_validator("LOG_LEVEL")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in ALLOWED_LOG_LEVELS:
            allowed = ", ".join(sorted(ALLOWED_LOG_LEVELS))
            raise ValueError(f"LOG_LEVEL must be one of: {allowed}. Got '{value}'.")
        return normalized

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Any) -> list[str]:
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                raise ValueError("CORS_ORIGINS must not be empty.")
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ORIGINS JSON must be a list of origin strings.")
                origins = [str(item).strip() for item in parsed if str(item).strip()]
            else:
                origins = [item.strip() for item in raw.split(",") if item.strip()]
        elif isinstance(value, list):
            origins = [str(item).strip() for item in value if str(item).strip()]
        else:
            raise ValueError("CORS_ORIGINS must be a list or comma-separated string.")

        if not origins:
            raise ValueError("CORS_ORIGINS must contain at least one origin.")
        for origin in origins:
            if not (origin.startswith("http://") or origin.startswith("https://")):
                raise ValueError(f"Invalid CORS origin '{origin}'.")
        return origins

    @model_validator(mode="after")
    def validate_database_and_fault_bounds(self) -> "DemoShopSettings":
        if self.FAULT_DEFAULT_DURATION_SECONDS > self.FAULT_MAX_DURATION_SECONDS:
            raise ValueError(
                "FAULT_DEFAULT_DURATION_SECONDS cannot exceed FAULT_MAX_DURATION_SECONDS."
            )

        if self.DEMO_SHOP_DATABASE_URL is not None and self.DEMO_SHOP_DATABASE_URL.strip():
            url = self.DEMO_SHOP_DATABASE_URL.strip()
            if self.RENDER:
                if url.startswith("postgres://"):
                    url = "postgresql+psycopg://" + url[len("postgres://") :]
                elif url.startswith("postgresql://"):
                    url = "postgresql+psycopg://" + url[len("postgresql://") :]
            if not url.startswith("postgresql+psycopg://"):
                raise ValueError(
                    "DEMO_SHOP_DATABASE_URL must use the 'postgresql+psycopg://' scheme."
                )
            self.DEMO_SHOP_DATABASE_URL = url
            return self

        missing = [
            name
            for name, val in (
                ("DEMO_SHOP_DB_HOST", self.DEMO_SHOP_DB_HOST),
                ("DEMO_SHOP_DB_USER", self.DEMO_SHOP_DB_USER),
                ("DEMO_SHOP_DB_PASSWORD", self.DEMO_SHOP_DB_PASSWORD),
                ("DEMO_SHOP_DB_NAME", self.DEMO_SHOP_DB_NAME),
            )
            if not val or not val.strip()
        ]
        if missing:
            raise ValueError(
                "Missing required Demo Shop database configuration. Provide "
                "DEMO_SHOP_DATABASE_URL or set: " + ", ".join(missing)
            )

        user = quote_plus(self.DEMO_SHOP_DB_USER.strip())
        password = quote_plus(self.DEMO_SHOP_DB_PASSWORD.strip())
        host = self.DEMO_SHOP_DB_HOST.strip()
        db_name = self.DEMO_SHOP_DB_NAME.strip()
        self.DEMO_SHOP_DATABASE_URL = (
            f"postgresql+psycopg://{user}:{password}@{host}:{self.DEMO_SHOP_DB_PORT}/{db_name}"
        )
        return self

    @property
    def sqlalchemy_database_url(self) -> str:
        """Return the validated PostgreSQL connection URL for Demo Shop."""
        if not self.DEMO_SHOP_DATABASE_URL:
            raise ValueError("DEMO_SHOP_DATABASE_URL is not configured.")
        return self.DEMO_SHOP_DATABASE_URL

    @property
    def effective_port(self) -> int:
        """Return runtime HTTP port ($PORT overrides DEMO_SHOP_PORT)."""
        return self.PORT if self.PORT is not None else self.DEMO_SHOP_PORT

    @property
    def fault_injection_allowed(self) -> bool:
        """Fault injection requires both explicit opt-in and non-production test/demo env."""
        return (
            self.FAULT_INJECTION_ENABLED
            and self.ENVIRONMENT in FAULT_ELIGIBLE_ENVIRONMENTS
        )


@lru_cache(maxsize=1)
def get_settings() -> DemoShopSettings:
    """Load and cache validated Demo Shop settings."""
    return DemoShopSettings()

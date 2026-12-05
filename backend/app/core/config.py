"""Application configuration and structured logging setup."""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote_plus

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ALLOWED_ENVIRONMENTS = {"local", "demo", "development", "staging", "production", "test"}
ALLOWED_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
_ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    """Centralised application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=(".env", str(_ROOT_ENV_FILE)),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    APP_NAME: str = "Project Sentinel"
    APP_DESCRIPTION: str = (
        "AI-powered application monitoring, incident investigation, "
        "and controlled recovery platform."
    )
    APP_VERSION: str = "0.1.0"
    ENVIRONMENT: str = "development"
    LOG_LEVEL: str = "INFO"
    PORT: int = Field(default=8000, ge=1, le=65535)

    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173"]
    )

    # Database settings: provide DATABASE_URL directly or all POSTGRES_* connection parts.
    POSTGRES_HOST: str | None = None
    POSTGRES_PORT: int = Field(default=5432, ge=1, le=65535)
    POSTGRES_USER: str | None = None
    POSTGRES_PASSWORD: str | None = None
    POSTGRES_DB: str | None = None
    DATABASE_URL: str | None = None

    DB_POOL_SIZE: int = Field(default=5, ge=1, le=50)
    DB_MAX_OVERFLOW: int = Field(default=5, ge=0, le=50)
    DB_POOL_TIMEOUT: int = Field(default=5, ge=1, le=60)
    DB_CONNECT_TIMEOUT: int = Field(default=2, ge=1, le=30)

    @field_validator("APP_NAME", "APP_VERSION")
    @classmethod
    def validate_non_empty_string(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Value must not be empty.")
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
                try:
                    parsed = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"Invalid JSON in CORS_ORIGINS: {exc}") from exc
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
                raise ValueError(
                    f"Invalid CORS origin '{origin}'. Origins must start with http:// or https://."
                )
        return origins

    @model_validator(mode="after")
    def validate_database_configuration(self) -> "Settings":
        if self.DATABASE_URL is not None and self.DATABASE_URL.strip():
            url = self.DATABASE_URL.strip()
            if not url.startswith("postgresql+psycopg://"):
                raise ValueError(
                    "DATABASE_URL must use the 'postgresql+psycopg://' scheme."
                )
            self.DATABASE_URL = url
            return self

        missing = [
            name
            for name, val in (
                ("POSTGRES_HOST", self.POSTGRES_HOST),
                ("POSTGRES_USER", self.POSTGRES_USER),
                ("POSTGRES_PASSWORD", self.POSTGRES_PASSWORD),
                ("POSTGRES_DB", self.POSTGRES_DB),
            )
            if not val or not val.strip()
        ]
        if missing:
            raise ValueError(
                "Missing required database configuration. Provide DATABASE_URL or set: "
                + ", ".join(missing)
            )

        user = quote_plus(self.POSTGRES_USER.strip())
        password = quote_plus(self.POSTGRES_PASSWORD.strip())
        host = self.POSTGRES_HOST.strip()
        db = self.POSTGRES_DB.strip()
        self.DATABASE_URL = (
            f"postgresql+psycopg://{user}:{password}@{host}:{self.POSTGRES_PORT}/{db}"
        )
        return self

    @property
    def sqlalchemy_database_url(self) -> str:
        """Return the validated SQLAlchemy database URL."""
        if not self.DATABASE_URL:
            raise ValueError("DATABASE_URL is not configured.")
        return self.DATABASE_URL


class JsonLogFormatter(logging.Formatter):
    """Formats log records as single-line JSON payloads."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(log_level: str) -> None:
    """Configure root and uvicorn loggers with structured JSON formatting."""
    level = getattr(logging, log_level.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(level)

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access", "sqlalchemy.engine"):
        target_logger = logging.getLogger(logger_name)
        target_logger.handlers.clear()
        target_logger.propagate = True


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load and cache validated application settings."""
    return Settings()

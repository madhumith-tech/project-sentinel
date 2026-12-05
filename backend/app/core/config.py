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
    RENDER: bool = False

    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173"]
    )
    CORS_ORIGIN_REGEX: str | None = None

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

    # Phase 2 Monitoring, Storage & Detection Settings
    MONITORING_ENABLED: bool = True
    DEMO_SHOP_BASE_URL: str = "http://demo-shop:8001"
    MONITORING_INTERVAL_SECONDS: float = Field(default=5.0, gt=0)
    MONITORING_REQUEST_TIMEOUT_SECONDS: float = Field(default=3.0, gt=0)
    RATE_WINDOW_SECONDS: float = Field(default=30.0, gt=0)
    RATE_MIN_REQUESTS: int = Field(default=5, ge=1)
    METRIC_RETENTION_HOURS: float = Field(default=6.0, gt=0)
    METRIC_CLEANUP_INTERVAL_SECONDS: float = Field(default=600.0, gt=0)

    DETECTION_MIN_SAMPLES: int = Field(default=3, ge=1)
    DETECTION_SUSTAIN_SECONDS: float = Field(default=15.0, gt=0)
    DETECTION_UNAVAILABLE_SUSTAIN_SECONDS: float = Field(default=12.0, gt=0)
    RECOVERY_CONFIRM_SECONDS: float = Field(default=30.0, gt=0)
    DETECTION_ERROR_RATE_THRESHOLD: float = Field(default=0.20, gt=0, le=1.0)
    DETECTION_LATENCY_P95_THRESHOLD_SECONDS: float = Field(default=1.0, gt=0)
    DETECTION_DB_LATENCY_THRESHOLD_SECONDS: float = Field(default=0.5, gt=0)
    DETECTION_DB_POOL_UTILIZATION_THRESHOLD: float = Field(default=0.80, gt=0, le=1.0)
    DIAGNOSTIC_EVENTS_EVIDENCE_LIMIT: int = Field(default=50, ge=1, le=500)

    # Phase 3 AI Incident Investigation (Adaption AI + Gemini REST + Local Fallback)
    ADAPTION_AI_ENABLED: bool = False
    ADAPTION_API_KEY: str = ""
    ADAPTION_AI_BASE_URL: str = "https://api.prod.adaptionlabs.ai"
    ADAPTION_AI_MODEL: str = ""
    GEMINI_API_ENABLED: bool = False
    GEMINI_API_KEY: str = ""
    GEMINI_AI_MODEL: str = "gemini-2.5-flash"
    AI_REQUEST_TIMEOUT_SECONDS: float = Field(default=60.0, gt=0)
    AI_MAX_RETRIES: int = Field(default=2, ge=0, le=5)
    AI_AUTO_INVESTIGATE: bool = True
    AI_AUTO_INVESTIGATE_DELAY_SECONDS: float = Field(default=20.0, ge=0)

    # Phase 4 Controlled Recovery & Internal Docker Executor
    RECOVERY_OPERATOR_TOKEN: str = ""
    RECOVERY_EXECUTOR_URL: str = "http://recovery-executor:8090"
    RECOVERY_EXECUTOR_SHARED_SECRET: str = ""
    RECOVERY_REQUEST_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0)
    RECOVERY_APPROVAL_TTL_SECONDS: int = Field(default=600, ge=60, le=3600)
    AUTONOMOUS_RECOVERY_ENABLED: bool = False

    # Phase 5 Recovery Verification
    RECOVERY_VERIFICATION_ENABLED: bool = True
    RECOVERY_VERIFICATION_INTERVAL_SECONDS: float = Field(default=5.0, gt=0)
    RECOVERY_VERIFICATION_REQUIRED_PASSES: int = Field(default=6, ge=1)
    RECOVERY_VERIFICATION_TIMEOUT_SECONDS: float = Field(default=180.0, gt=0)
    RECOVERY_VERIFICATION_MAX_RUNS: int = Field(default=3, ge=1)

    # Phase 6 Incident Intelligence & Early Warnings
    INTELLIGENCE_ENABLED: bool = True
    INTELLIGENCE_REFRESH_INTERVAL_SECONDS: float = Field(default=60.0, gt=0)
    INTELLIGENCE_RECURRENCE_WINDOW_HOURS: float = Field(default=24.0, gt=0)
    INTELLIGENCE_WARNING_MIN_SAMPLES: int = Field(default=6, ge=2)
    INTELLIGENCE_WARNING_RECENT_MINUTES: float = Field(default=5.0, gt=0)
    INTELLIGENCE_WARNING_BASELINE_MINUTES: float = Field(default=20.0, gt=0)
    INTELLIGENCE_SERVICE_HIGH_RISK_INCIDENTS: int = Field(default=5, ge=1)
    INTELLIGENCE_SERVICE_MODERATE_RISK_INCIDENTS: int = Field(default=2, ge=1)

    @field_validator("DEMO_SHOP_BASE_URL", "ADAPTION_AI_BASE_URL", "RECOVERY_EXECUTOR_URL")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if cleaned and "://" not in cleaned:
            scheme = "https://" if ".onrender.com" in cleaned else "http://"
            cleaned = f"{scheme}{cleaned}"
        if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            raise ValueError(
                f"URL must start with http:// or https://. Got '{value}'."
            )
        return cleaned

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
            if self.RENDER:
                if url.startswith("postgres://"):
                    url = "postgresql+psycopg://" + url[len("postgres://") :]
                elif url.startswith("postgresql://"):
                    url = "postgresql+psycopg://" + url[len("postgresql://") :]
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

    @model_validator(mode="after")
    def validate_monitoring_windows(self) -> "Settings":
        if self.MONITORING_REQUEST_TIMEOUT_SECONDS >= self.MONITORING_INTERVAL_SECONDS:
            raise ValueError(
                "MONITORING_REQUEST_TIMEOUT_SECONDS must be strictly less than "
                "MONITORING_INTERVAL_SECONDS."
            )
        if self.RATE_WINDOW_SECONDS < 2.0 * self.MONITORING_INTERVAL_SECONDS:
            raise ValueError(
                "RATE_WINDOW_SECONDS must be at least 2x MONITORING_INTERVAL_SECONDS."
            )
        min_span = (self.DETECTION_MIN_SAMPLES - 1) * self.MONITORING_INTERVAL_SECONDS
        for field_name, window_val in (
            ("DETECTION_SUSTAIN_SECONDS", self.DETECTION_SUSTAIN_SECONDS),
            (
                "DETECTION_UNAVAILABLE_SUSTAIN_SECONDS",
                self.DETECTION_UNAVAILABLE_SUSTAIN_SECONDS,
            ),
            ("RECOVERY_CONFIRM_SECONDS", self.RECOVERY_CONFIRM_SECONDS),
        ):
            if window_val < min_span:
                raise ValueError(
                    f"{field_name} ({window_val}s) must be >= "
                    f"(DETECTION_MIN_SAMPLES - 1) * MONITORING_INTERVAL_SECONDS ({min_span}s)."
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

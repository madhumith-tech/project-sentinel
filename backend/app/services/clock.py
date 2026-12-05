"""Injectable UTC clock abstraction for deterministic monitoring and tests."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol


class Clock(Protocol):
    """Protocol returning timezone-aware UTC timestamps."""

    def now(self) -> datetime:
        """Return the current UTC datetime."""
        ...


class SystemClock:
    """Default wall-clock UTC time provider."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

"""ORM model for stored derived metric samples in the Sentinel database."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Double, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class MetricSample(Base):
    """Time-series sample produced by each Sentinel monitoring cycle."""

    __tablename__ = "metric_samples"
    __table_args__ = (
        Index("ix_metric_samples_name_collected_at", "metric_name", "collected_at"),
        Index("ix_metric_samples_collected_at", "collected_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    metric_name: Mapped[str] = mapped_column(String(128), nullable=False)
    labels: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    value: Mapped[float | None] = mapped_column(Double, nullable=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False)

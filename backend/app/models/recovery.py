"""SQLAlchemy ORM models for Phase 4 controlled recovery plans, approvals, and executions."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class RecoveryAction(str, Enum):
    RESTART_SERVICE = "RESTART_SERVICE"
    START_SERVICE = "START_SERVICE"
    DEACTIVATE_FAULT = "DEACTIVATE_FAULT"
    NO_SAFE_ACTION = "NO_SAFE_ACTION"


class RecoveryRisk(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class RecoveryPlanStatus(str, Enum):
    PROPOSED = "PROPOSED"
    VALIDATED = "VALIDATED"
    REJECTED = "REJECTED"


class RecoveryApprovalStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class RecoveryExecutionStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class RecoveryVerificationStatus(str, Enum):
    NOT_VERIFIED = "NOT_VERIFIED"
    PENDING = "PENDING"
    VERIFYING = "VERIFYING"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    INCONCLUSIVE = "INCONCLUSIVE"
    TIMED_OUT = "TIMED_OUT"


class VerificationCheckType(str, Enum):
    CONTAINER_RUNNING = "CONTAINER_RUNNING"
    DEMO_SHOP_HEALTH = "DEMO_SHOP_HEALTH"
    ORIGINAL_RULE_CLEAR = "ORIGINAL_RULE_CLEAR"
    NO_RELATED_INCIDENTS = "NO_RELATED_INCIDENTS"


class ObservationResult(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"


class RecoveryPlan(Base):
    """Deterministic recovery plan generated for an incident after AI investigation."""

    __tablename__ = "recovery_plans"
    __table_args__ = (
        Index("ix_recovery_plans_incident_id", "incident_id"),
        Index("ix_recovery_plans_investigation_id", "investigation_id"),
        Index("ix_recovery_plans_status", "status"),
        Index("ix_recovery_plans_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False
    )
    investigation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    target: Mapped[str | None] = mapped_column(String(64), nullable=True)
    risk: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    policy_result: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    approval: Mapped[RecoveryApproval | None] = relationship(
        back_populates="plan",
        uselist=False,
        cascade="all, delete-orphan",
    )
    execution: Mapped[RecoveryExecution | None] = relationship(
        back_populates="plan",
        uselist=False,
        cascade="all, delete-orphan",
    )


class RecoveryApproval(Base):
    """Single-decision human approval bound to one recovery plan."""

    __tablename__ = "recovery_approvals"
    __table_args__ = (
        UniqueConstraint("plan_id", name="uq_recovery_approvals_plan_id"),
        CheckConstraint(
            "(status = 'PENDING') OR (decided_at IS NOT NULL)",
            name="ck_recovery_approvals_decided_at_required",
        ),
        Index("ix_recovery_approvals_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("recovery_plans.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    plan: Mapped[RecoveryPlan] = relationship(back_populates="approval")


class RecoveryExecution(Base):
    """Audit record for one recovery execution against an allowlisted target."""

    __tablename__ = "recovery_executions"
    __table_args__ = (
        UniqueConstraint("plan_id", name="uq_recovery_executions_plan_id"),
        Index(
            "uq_recovery_executions_active_target",
            "target",
            unique=True,
            postgresql_where=text("status IN ('QUEUED', 'RUNNING')"),
        ),
        Index("ix_recovery_executions_incident_id", "incident_id"),
        Index("ix_recovery_executions_status", "status"),
        Index("ix_recovery_executions_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("recovery_plans.id", ondelete="CASCADE"), nullable=False
    )
    incident_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    target: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    before_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    verification_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=RecoveryVerificationStatus.NOT_VERIFIED.value,
        server_default=RecoveryVerificationStatus.NOT_VERIFIED.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    plan: Mapped[RecoveryPlan] = relationship(back_populates="execution")
    verifications: Mapped[list[RecoveryVerification]] = relationship(
        back_populates="execution",
        cascade="all, delete-orphan",
    )


class RecoveryVerification(Base):
    """Post-recovery verification run for a SUCCEEDED recovery execution."""

    __tablename__ = "recovery_verifications"
    __table_args__ = (
        UniqueConstraint("execution_id", "run_number", name="uq_recovery_verifications_exec_run"),
        Index(
            "uq_recovery_verifications_active_execution",
            "execution_id",
            unique=True,
            postgresql_where=text("status IN ('PENDING', 'VERIFYING')"),
        ),
        Index("ix_recovery_verifications_execution_id", "execution_id"),
        Index("ix_recovery_verifications_incident_id", "incident_id"),
        Index("ix_recovery_verifications_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    execution_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("recovery_executions.id", ondelete="CASCADE"), nullable=False
    )
    incident_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False
    )
    run_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    required_passes: Mapped[int] = mapped_column(Integer, nullable=False)
    current_streak: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_checks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed_checks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    baseline_started_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deadline_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    execution: Mapped[RecoveryExecution] = relationship(back_populates="verifications")
    observations: Mapped[list[VerificationObservation]] = relationship(
        back_populates="verification",
        cascade="all, delete-orphan",
    )


class VerificationObservation(Base):
    """Single check observation captured during a recovery verification cycle."""

    __tablename__ = "verification_observations"
    __table_args__ = (
        Index("ix_verification_observations_verification_id", "verification_id"),
        Index("ix_verification_observations_observed_at", "observed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    verification_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("recovery_verifications.id", ondelete="CASCADE"),
        nullable=False,
    )
    cycle_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    check_type: Mapped[str] = mapped_column(String(64), nullable=False)
    result: Mapped[str] = mapped_column(String(16), nullable=False)
    observed_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    expected_condition: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    verification: Mapped[RecoveryVerification] = relationship(back_populates="observations")

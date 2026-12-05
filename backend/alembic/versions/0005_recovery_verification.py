"""Create Phase 5 recovery_verifications and verification_observations tables.

Revision ID: 0005_recovery_verification
Revises: 0004_incident_recoveries
Create Date: 2026-12-05 19:55:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_recovery_verification"
down_revision: Union[str, Sequence[str], None] = "0004_incident_recoveries"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "recovery_verifications",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("execution_id", sa.Integer(), nullable=False),
        sa.Column("incident_id", sa.Integer(), nullable=False),
        sa.Column("run_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("required_passes", sa.Integer(), nullable=False),
        sa.Column("current_streak", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_checks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("passed_checks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("baseline_started_at", sa.String(length=64), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"], ["recovery_executions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"], ["incidents.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "execution_id", "run_number", name="uq_recovery_verifications_exec_run"
        ),
    )
    op.create_index(
        "uq_recovery_verifications_active_execution",
        "recovery_verifications",
        ["execution_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING', 'VERIFYING')"),
    )
    op.create_index(
        "ix_recovery_verifications_execution_id",
        "recovery_verifications",
        ["execution_id"],
    )
    op.create_index(
        "ix_recovery_verifications_incident_id",
        "recovery_verifications",
        ["incident_id"],
    )
    op.create_index(
        "ix_recovery_verifications_status", "recovery_verifications", ["status"]
    )

    op.create_table(
        "verification_observations",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("verification_id", sa.Integer(), nullable=False),
        sa.Column("cycle_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("check_type", sa.String(length=64), nullable=False),
        sa.Column("result", sa.String(length=16), nullable=False),
        sa.Column("observed_value", sa.Text(), nullable=True),
        sa.Column("expected_condition", sa.Text(), nullable=False),
        sa.Column(
            "evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["verification_id"], ["recovery_verifications.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_verification_observations_verification_id",
        "verification_observations",
        ["verification_id"],
    )
    op.create_index(
        "ix_verification_observations_observed_at",
        "verification_observations",
        ["observed_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_verification_observations_observed_at",
        table_name="verification_observations",
    )
    op.drop_index(
        "ix_verification_observations_verification_id",
        table_name="verification_observations",
    )
    op.drop_table("verification_observations")

    op.drop_index(
        "ix_recovery_verifications_status", table_name="recovery_verifications"
    )
    op.drop_index(
        "ix_recovery_verifications_incident_id", table_name="recovery_verifications"
    )
    op.drop_index(
        "ix_recovery_verifications_execution_id", table_name="recovery_verifications"
    )
    op.drop_index(
        "uq_recovery_verifications_active_execution",
        table_name="recovery_verifications",
    )
    op.drop_table("recovery_verifications")

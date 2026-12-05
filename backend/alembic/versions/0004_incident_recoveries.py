"""Create Phase 4 recovery_plans, recovery_approvals, and recovery_executions tables.

Revision ID: 0004_incident_recoveries
Revises: 0003_ai_investigations
Create Date: 2026-12-05 19:30:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_incident_recoveries"
down_revision: Union[str, Sequence[str], None] = "0003_ai_investigations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "recovery_plans",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("incident_id", sa.Integer(), nullable=False),
        sa.Column("investigation_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("target", sa.String(length=64), nullable=True),
        sa.Column("risk", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "policy_result",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"], ["incidents.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["investigation_id"], ["investigations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_recovery_plans_incident_id", "recovery_plans", ["incident_id"]
    )
    op.create_index(
        "ix_recovery_plans_investigation_id",
        "recovery_plans",
        ["investigation_id"],
    )
    op.create_index("ix_recovery_plans_status", "recovery_plans", ["status"])
    op.create_index(
        "ix_recovery_plans_created_at", "recovery_plans", ["created_at"]
    )

    op.create_table(
        "recovery_approvals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("plan_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'PENDING') OR (decided_at IS NOT NULL)",
            name="ck_recovery_approvals_decided_at_required",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"], ["recovery_plans.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("plan_id", name="uq_recovery_approvals_plan_id"),
    )
    op.create_index(
        "ix_recovery_approvals_status", "recovery_approvals", ["status"]
    )

    op.create_table(
        "recovery_executions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("plan_id", sa.Integer(), nullable=False),
        sa.Column("incident_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("target", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "before_state",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "after_state",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "verification_status",
            sa.String(length=32),
            server_default="NOT_VERIFIED",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"], ["incidents.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"], ["recovery_plans.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("plan_id", name="uq_recovery_executions_plan_id"),
    )
    op.create_index(
        "uq_recovery_executions_active_target",
        "recovery_executions",
        ["target"],
        unique=True,
        postgresql_where=sa.text("status IN ('QUEUED', 'RUNNING')"),
    )
    op.create_index(
        "ix_recovery_executions_incident_id",
        "recovery_executions",
        ["incident_id"],
    )
    op.create_index(
        "ix_recovery_executions_status", "recovery_executions", ["status"]
    )
    op.create_index(
        "ix_recovery_executions_created_at",
        "recovery_executions",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_recovery_executions_created_at", table_name="recovery_executions"
    )
    op.drop_index("ix_recovery_executions_status", table_name="recovery_executions")
    op.drop_index(
        "ix_recovery_executions_incident_id", table_name="recovery_executions"
    )
    op.drop_index(
        "uq_recovery_executions_active_target", table_name="recovery_executions"
    )
    op.drop_table("recovery_executions")

    op.drop_index("ix_recovery_approvals_status", table_name="recovery_approvals")
    op.drop_table("recovery_approvals")

    op.drop_index("ix_recovery_plans_created_at", table_name="recovery_plans")
    op.drop_index("ix_recovery_plans_status", table_name="recovery_plans")
    op.drop_index(
        "ix_recovery_plans_investigation_id", table_name="recovery_plans"
    )
    op.drop_index("ix_recovery_plans_incident_id", table_name="recovery_plans")
    op.drop_table("recovery_plans")

"""Create Phase 6 operational_insights table.

Revision ID: 0006_incident_intelligence
Revises: 0005_recovery_verification
Create Date: 2026-12-05 21:40:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_incident_intelligence"
down_revision: Union[str, Sequence[str], None] = "0005_recovery_verification"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "operational_insights",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("service", sa.String(length=64), nullable=False),
        sa.Column("incident_id", sa.Integer(), nullable=True),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column(
            "evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("dedup_key", sa.String(length=255), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["incident_id"], ["incidents.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_operational_insights_active_dedup_key",
        "operational_insights",
        ["dedup_key"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index(
        "ix_operational_insights_status", "operational_insights", ["status"]
    )
    op.create_index(
        "ix_operational_insights_type", "operational_insights", ["type"]
    )
    op.create_index(
        "ix_operational_insights_service", "operational_insights", ["service"]
    )
    op.create_index(
        "ix_operational_insights_created_at",
        "operational_insights",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_operational_insights_created_at", table_name="operational_insights"
    )
    op.drop_index(
        "ix_operational_insights_service", table_name="operational_insights"
    )
    op.drop_index("ix_operational_insights_type", table_name="operational_insights")
    op.drop_index(
        "ix_operational_insights_status", table_name="operational_insights"
    )
    op.drop_index(
        "uq_operational_insights_active_dedup_key",
        table_name="operational_insights",
    )
    op.drop_table("operational_insights")

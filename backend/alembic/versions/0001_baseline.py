"""Baseline empty migration for Project Sentinel Phase 0.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-05 00:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

# revision identifiers, used by Alembic.
revision: str = "0001_baseline"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Phase 0 baseline revision; no business tables are created yet."""
    pass


def downgrade() -> None:
    """Revert Phase 0 baseline revision."""
    pass

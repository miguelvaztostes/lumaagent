"""Persist deterministic evidence statistics (baseline, coverage, freshness).

Revision ID: 20261210_0003
Revises: 20261210_0002
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261210_0003"
down_revision: str | None = "20261210_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "evidence",
        sa.Column("statistics", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_index(
        "ix_evidence_tenant_fingerprint",
        "evidence",
        ["tenant_id", "query_fingerprint"],
    )


def downgrade() -> None:
    op.drop_index("ix_evidence_tenant_fingerprint", table_name="evidence")
    op.drop_column("evidence", "statistics")

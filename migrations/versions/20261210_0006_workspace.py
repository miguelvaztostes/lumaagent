"""Investigation transitions (timeline) and human feedback.

Revision ID: 20261210_0006
Revises: 20261210_0005
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261210_0006"
down_revision: str | None = "20261210_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RLS_TENANT_EXPRESSION = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
TABLES = ("investigation_transitions", "investigation_feedback")
STATES = (
    "received",
    "enriching",
    "investigating",
    "reviewing",
    "completed",
    "inconclusive",
    "escalated",
    "cancelled",
    "failed",
)


def _uuid(name: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def _investigation_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", "investigation_id"],
        ["investigations.tenant_id", "investigations.investigation_id"],
        ondelete="CASCADE",
        name=f"fk_{table}_investigation",
    )


def upgrade() -> None:
    states = ", ".join(f"'{state}'" for state in STATES)
    op.create_table(
        "investigation_transitions",
        sa.Column("transition_id", postgresql.UUID(as_uuid=True), primary_key=True),
        _uuid("tenant_id"),
        _uuid("investigation_id"),
        sa.Column("to_state", sa.String(32), nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        _investigation_fk("transitions"),
        sa.CheckConstraint(f"to_state IN ({states})", name="ck_transitions_state"),
    )
    op.create_index(
        "ix_transitions_investigation",
        "investigation_transitions",
        ["tenant_id", "investigation_id", "at"],
    )
    op.create_table(
        "investigation_feedback",
        sa.Column("feedback_id", postgresql.UUID(as_uuid=True), primary_key=True),
        _uuid("tenant_id"),
        _uuid("investigation_id"),
        sa.Column("author", sa.String(128), nullable=False),
        sa.Column("verdict", sa.String(32), nullable=False),
        sa.Column("actual_cause", sa.String(2000), nullable=True),
        sa.Column("action_taken", sa.String(2000), nullable=True),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        _investigation_fk("feedback"),
        sa.CheckConstraint(
            "verdict IN ('confirmed', 'partially_correct', 'incorrect', 'false_positive')",
            name="ck_feedback_verdict",
        ),
        sa.CheckConstraint(
            "outcome IN ('resolved', 'mitigated', 'unresolved', 'unknown')",
            name="ck_feedback_outcome",
        ),
    )
    op.create_index(
        "ix_feedback_investigation",
        "investigation_feedback",
        ["tenant_id", "investigation_id", "created_at"],
    )
    for table in TABLES:
        op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
        op.execute(sa.text(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY'))
        op.execute(
            sa.text(
                f'CREATE POLICY "{table}_tenant_isolation" ON "{table}" '
                f"USING ({RLS_TENANT_EXPRESSION}) WITH CHECK ({RLS_TENANT_EXPRESSION})"
            )
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(sa.text(f'DROP POLICY IF EXISTS "{table}_tenant_isolation" ON "{table}"'))
    op.drop_index("ix_feedback_investigation", table_name="investigation_feedback")
    op.drop_table("investigation_feedback")
    op.drop_index("ix_transitions_investigation", table_name="investigation_transitions")
    op.drop_table("investigation_transitions")

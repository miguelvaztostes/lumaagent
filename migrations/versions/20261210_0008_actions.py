"""Action controller: proposed remediation plans with four-eyes approval and an audit trail.

Revision ID: 20261210_0008
Revises: 20261210_0007
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261210_0008"
down_revision: str | None = "20261210_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RLS_TENANT_EXPRESSION = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
TABLES = ("action_plans", "action_events")
STATES = (
    "proposed",
    "approved",
    "rejected",
    "expired",
    "cancelled",
    "executing",
    "succeeded",
    "failed",
    "verify_failed",
)


def _uuid(name: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "action_plans",
        sa.Column("plan_id", postgresql.UUID(as_uuid=True), primary_key=True),
        _uuid("tenant_id"),
        _uuid("resource_id"),
        _uuid("investigation_id", nullable=True),
        sa.Column("action", sa.String(48), nullable=False),
        sa.Column("params", postgresql.JSONB(), nullable=False),
        sa.Column("reason", sa.String(600), nullable=False),
        sa.Column("risk", sa.String(16), nullable=False),
        sa.Column("plan_hash", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("executor", sa.String(32), nullable=False),
        sa.Column("dry_run", postgresql.JSONB(), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("proposed_by", sa.String(128), nullable=False),
        sa.Column("approved_by", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "resource_id"],
            ["resources.tenant_id", "resources.resource_id"],
            name="fk_action_plans_resource",
        ),
        sa.UniqueConstraint("tenant_id", "plan_id", name="uq_action_plans_tenant_id"),
        sa.CheckConstraint(
            "state IN (" + ", ".join(f"'{s}'" for s in STATES) + ")", name="ck_action_plans_state"
        ),
        sa.CheckConstraint(
            "approved_by IS NULL OR approved_by <> proposed_by", name="ck_action_plans_four_eyes"
        ),
        sa.CheckConstraint("risk IN ('low', 'medium', 'high')", name="ck_action_plans_risk"),
    )
    op.create_index("ix_action_plans_tenant_created", "action_plans", ["tenant_id", "created_at"])
    op.create_index(
        "ux_action_plans_one_running_per_resource",
        "action_plans",
        ["tenant_id", "resource_id"],
        unique=True,
        postgresql_where=sa.text("state = 'executing'"),
    )
    op.create_table(
        "action_events",
        sa.Column("event_id", postgresql.UUID(as_uuid=True), primary_key=True),
        _uuid("tenant_id"),
        _uuid("plan_id"),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("detail", sa.String(400), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "plan_id"],
            ["action_plans.tenant_id", "action_plans.plan_id"],
            name="fk_action_events_plan",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_action_events_plan", "action_events", ["tenant_id", "plan_id", "at"])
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
    op.drop_index("ix_action_events_plan", table_name="action_events")
    op.drop_table("action_events")
    op.drop_index("ux_action_plans_one_running_per_resource", table_name="action_plans")
    op.drop_index("ix_action_plans_tenant_created", table_name="action_plans")
    op.drop_table("action_plans")

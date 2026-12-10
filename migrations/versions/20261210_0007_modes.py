"""Modes: work sessions, versioned artifacts with review, and the maturity trail.

Revision ID: 20261210_0007
Revises: 20261210_0006
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261210_0007"
down_revision: str | None = "20261210_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RLS_TENANT_EXPRESSION = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
TABLES = ("work_sessions", "artifacts", "artifact_versions", "maturity_stages")
MODES = (
    "diagnosis",
    "discovery",
    "observability",
    "business_observability",
    "slo",
    "postmortem",
    "automation",
    "cicd",
    "iac",
    "readiness",
)
STAGES = (
    "inventory",
    "journeys",
    "instrumentation",
    "collection",
    "slo",
    "alerting",
    "runbooks",
    "postmortem",
    "automation",
    "delivery",
)


def _uuid(name: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    op.create_table(
        "work_sessions",
        sa.Column("session_id", postgresql.UUID(as_uuid=True), primary_key=True),
        _uuid("tenant_id"),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        _uuid("service_id", nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "service_id"],
            ["topology_services.tenant_id", "topology_services.service_id"],
            name="fk_work_sessions_service",
        ),
        sa.UniqueConstraint("tenant_id", "session_id", name="uq_work_sessions_tenant_id"),
        sa.CheckConstraint(f"mode IN ({_in(MODES)})", name="ck_work_sessions_mode"),
        sa.CheckConstraint("state IN ('open', 'closed')", name="ck_work_sessions_state"),
    )
    op.create_index("ix_work_sessions_tenant_created", "work_sessions", ["tenant_id", "created_at"])
    op.create_table(
        "artifacts",
        sa.Column("artifact_id", postgresql.UUID(as_uuid=True), primary_key=True),
        _uuid("tenant_id"),
        _uuid("session_id"),
        sa.Column("kind", sa.String(48), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("media_type", sa.String(48), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["work_sessions.tenant_id", "work_sessions.session_id"],
            name="fk_artifacts_session",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("tenant_id", "artifact_id", name="uq_artifacts_tenant_id"),
        sa.UniqueConstraint("tenant_id", "session_id", "name", name="uq_artifacts_session_name"),
    )
    op.create_table(
        "artifact_versions",
        sa.Column("version_id", postgresql.UUID(as_uuid=True), primary_key=True),
        _uuid("tenant_id"),
        _uuid("artifact_id"),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("sources", postgresql.JSONB(), nullable=False),
        sa.Column("gaps", postgresql.JSONB(), nullable=False),
        sa.Column("author", sa.String(128), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reviewed_by", sa.String(128), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.String(2000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "artifact_id"],
            ["artifacts.tenant_id", "artifacts.artifact_id"],
            name="fk_artifact_versions_artifact",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("tenant_id", "artifact_id", "version", name="uq_artifact_versions"),
        sa.CheckConstraint("version >= 1", name="ck_artifact_versions_version"),
        sa.CheckConstraint(
            "status IN ('draft', 'approved', 'rejected')", name="ck_artifact_versions_status"
        ),
        sa.CheckConstraint(
            "(status = 'draft') = (reviewed_by IS NULL)", name="ck_artifact_versions_review"
        ),
        sa.CheckConstraint(
            "reviewed_by IS NULL OR reviewed_by <> author",
            name="ck_artifact_versions_four_eyes",
        ),
        sa.CheckConstraint("length(content) <= 262144", name="ck_artifact_versions_size"),
    )
    op.create_table(
        "maturity_stages",
        _uuid("tenant_id"),
        _uuid("service_id"),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("note", sa.String(2000), nullable=True),
        sa.Column("evidence", postgresql.JSONB(), nullable=False),
        sa.Column("updated_by", sa.String(128), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "service_id", "stage"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "service_id"],
            ["topology_services.tenant_id", "topology_services.service_id"],
            name="fk_maturity_service",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(f"stage IN ({_in(STAGES)})", name="ck_maturity_stage"),
        sa.CheckConstraint(
            "status IN ('not_started', 'in_progress', 'done', 'not_applicable')",
            name="ck_maturity_status",
        ),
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
    op.drop_table("maturity_stages")
    op.drop_table("artifact_versions")
    op.drop_table("artifacts")
    op.drop_index("ix_work_sessions_tenant_created", table_name="work_sessions")
    op.drop_table("work_sessions")

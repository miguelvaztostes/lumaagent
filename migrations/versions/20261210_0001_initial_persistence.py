"""Create tenant-scoped persistence, queue and checkpoints.

Revision ID: 20261210_0001
Revises: None
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261210_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = (
    "tenants",
    "resources",
    "events",
    "investigations",
    "evidence",
    "hypotheses",
    "investigation_jobs",
    "investigation_checkpoints",
)

RLS_TENANT_EXPRESSION = (
    "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
)


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("slug", sa.String(63), nullable=False, unique=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("policy_version >= 1", name="ck_tenants_policy_version"),
    )

    op.create_table(
        "resources",
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("external_id", sa.String(256), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("environment", sa.String(32), nullable=False),
        sa.Column("owner", sa.String(160), nullable=True),
        sa.Column("criticality", sa.String(32), nullable=False),
        sa.Column(
            "tags",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "resource_id",
            name="uq_resources_tenant_resource",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "provider",
            "external_id",
            name="uq_resources_external_identity",
        ),
    )

    op.create_table(
        "events",
        sa.Column("event_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("source_event_id", sa.String(256), nullable=False),
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("severity", sa.String(32), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "labels",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "resource_id"],
            ["resources.tenant_id", "resources.resource_id"],
            name="fk_events_tenant_resource",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "source",
            "source_event_id",
            name="uq_events_source_identity",
        ),
    )
    op.create_index("ix_events_tenant_occurred", "events", ["tenant_id", "occurred_at"])

    op.create_table(
        "investigations",
        sa.Column("investigation_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("incident_id", sa.String(256), nullable=True),
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("policy_snapshot", sa.String(128), nullable=False),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("model_version", sa.String(128), nullable=True),
        sa.Column("budget", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "resource_id"],
            ["resources.tenant_id", "resources.resource_id"],
            name="fk_investigations_tenant_resource",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "investigation_id",
            name="uq_investigations_tenant_investigation",
        ),
    )
    op.create_index(
        "ix_investigations_tenant_state",
        "investigations",
        ["tenant_id", "state"],
    )

    op.create_table(
        "evidence",
        sa.Column("evidence_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("investigation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("query_fingerprint", sa.String(64), nullable=False),
        sa.Column("interval_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("interval_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("result_hash", sa.String(64), nullable=False),
        sa.Column("quality", sa.String(32), nullable=False),
        sa.Column("redaction", sa.String(32), nullable=False),
        sa.Column("sensitivity", sa.String(32), nullable=False),
        sa.Column("source_ref", sa.String(512), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("unit", sa.String(64), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "resource_id"],
            ["resources.tenant_id", "resources.resource_id"],
            name="fk_evidence_tenant_resource",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "investigation_id"],
            ["investigations.tenant_id", "investigations.investigation_id"],
            name="fk_evidence_tenant_investigation",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_evidence_tenant_investigation",
        "evidence",
        ["tenant_id", "investigation_id"],
    )

    op.create_table(
        "hypotheses",
        sa.Column("hypothesis_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("investigation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("confidence", sa.String(32), nullable=False),
        sa.Column(
            "supports",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            nullable=False,
            server_default=sa.text("'{}'::uuid[]"),
        ),
        sa.Column(
            "refutes",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            nullable=False,
            server_default=sa.text("'{}'::uuid[]"),
        ),
        sa.Column(
            "missing",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("reasoning_summary", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "investigation_id"],
            ["investigations.tenant_id", "investigations.investigation_id"],
            name="fk_hypotheses_tenant_investigation",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_hypotheses_tenant_investigation",
        "hypotheses",
        ["tenant_id", "investigation_id"],
    )

    op.create_table(
        "investigation_jobs",
        sa.Column("job_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("investigation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_owner", sa.String(128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "investigation_id"],
            ["investigations.tenant_id", "investigations.investigation_id"],
            name="fk_jobs_tenant_investigation",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("tenant_id", "investigation_id", name="uq_jobs_investigation"),
    )
    op.create_index(
        "ix_jobs_claim",
        "investigation_jobs",
        ["tenant_id", "state", "available_at"],
    )

    op.create_table(
        "investigation_checkpoints",
        sa.Column("checkpoint_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("investigation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("state", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "investigation_id"],
            ["investigations.tenant_id", "investigations.investigation_id"],
            name="fk_checkpoints_tenant_investigation",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "investigation_id",
            "sequence",
            name="uq_checkpoints_sequence",
        ),
        sa.CheckConstraint("sequence >= 0", name="ck_checkpoints_sequence"),
    )
    op.create_index(
        "ix_checkpoints_latest",
        "investigation_checkpoints",
        ["tenant_id", "investigation_id", "sequence"],
    )

    for table in TENANT_TABLES:
        op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
        op.execute(sa.text(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY'))
        op.execute(
            sa.text(
                f'CREATE POLICY "{table}_tenant_isolation" ON "{table}" '
                f"USING ({RLS_TENANT_EXPRESSION}) "
                f"WITH CHECK ({RLS_TENANT_EXPRESSION})"
            )
        )


def downgrade() -> None:
    for table in reversed(TENANT_TABLES):
        op.execute(sa.text(f'DROP POLICY IF EXISTS "{table}_tenant_isolation" ON "{table}"'))

    op.drop_index("ix_checkpoints_latest", table_name="investigation_checkpoints")
    op.drop_table("investigation_checkpoints")
    op.drop_index("ix_jobs_claim", table_name="investigation_jobs")
    op.drop_table("investigation_jobs")
    op.drop_index("ix_hypotheses_tenant_investigation", table_name="hypotheses")
    op.drop_table("hypotheses")
    op.drop_index("ix_evidence_tenant_investigation", table_name="evidence")
    op.drop_table("evidence")
    op.drop_index("ix_investigations_tenant_state", table_name="investigations")
    op.drop_table("investigations")
    op.drop_index("ix_events_tenant_occurred", table_name="events")
    op.drop_table("events")
    op.drop_table("resources")
    op.drop_table("tenants")

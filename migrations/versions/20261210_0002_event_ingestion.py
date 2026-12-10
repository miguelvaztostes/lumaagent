"""Authenticated, idempotent event ingestion.

Adds webhook integrations, replay-protection nonces and the link from an event to the
investigation it started.

Revision ID: 20261210_0002
Revises: 20261210_0001
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261210_0002"
down_revision: str | None = "20261210_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RLS_TENANT_EXPRESSION = (
    "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
)
# Before the tenant is known, the webhook transaction may read only the single active integration
# named by the request path. The row is then authenticated with its signing secret.
RLS_INTEGRATION_LOOKUP_EXPRESSION = (
    "integration_id = NULLIF(current_setting('app.integration_id', true), '')::uuid "
    "AND status = 'active'"
)
NEW_TENANT_TABLES = ("ingest_integrations", "ingest_nonces")


def upgrade() -> None:
    op.create_table(
        "ingest_integrations",
        sa.Column("integration_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("secret_ref", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id",
            "integration_id",
            name="uq_ingest_integrations_tenant_integration",
        ),
        sa.CheckConstraint(
            "source IN ('zabbix', 'alertmanager')",
            name="ck_ingest_integrations_source",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'disabled')",
            name="ck_ingest_integrations_status",
        ),
    )

    op.create_table(
        "ingest_nonces",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("integration_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("nonce", sa.String(128), nullable=False),
        sa.Column("body_sha256", sa.String(64), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "integration_id", "nonce", name="pk_ingest_nonces"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["ingest_integrations.tenant_id", "ingest_integrations.integration_id"],
            name="fk_ingest_nonces_tenant_integration",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_ingest_nonces_received", "ingest_nonces", ["tenant_id", "received_at"])

    op.add_column(
        "events",
        sa.Column("investigation_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_events_tenant_investigation",
        "events",
        "investigations",
        ["tenant_id", "investigation_id"],
        ["tenant_id", "investigation_id"],
        ondelete="SET NULL (investigation_id)",
    )

    for table in NEW_TENANT_TABLES:
        op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
        op.execute(sa.text(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY'))
        op.execute(
            sa.text(
                f'CREATE POLICY "{table}_tenant_isolation" ON "{table}" '
                f"USING ({RLS_TENANT_EXPRESSION}) "
                f"WITH CHECK ({RLS_TENANT_EXPRESSION})"
            )
        )
    op.execute(
        sa.text(
            'CREATE POLICY "ingest_integrations_authentication_lookup" '
            'ON "ingest_integrations" FOR SELECT '
            f"USING ({RLS_INTEGRATION_LOOKUP_EXPRESSION})"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            'DROP POLICY IF EXISTS "ingest_integrations_authentication_lookup" '
            'ON "ingest_integrations"'
        )
    )
    for table in reversed(NEW_TENANT_TABLES):
        op.execute(sa.text(f'DROP POLICY IF EXISTS "{table}_tenant_isolation" ON "{table}"'))
    op.drop_constraint("fk_events_tenant_investigation", "events", type_="foreignkey")
    op.drop_column("events", "investigation_id")
    op.drop_index("ix_ingest_nonces_received", table_name="ingest_nonces")
    op.drop_table("ingest_nonces")
    op.drop_table("ingest_integrations")

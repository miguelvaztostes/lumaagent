"""Service catalog, resource-service links, dependencies and change events.

Revision ID: 20261210_0005
Revises: 20261210_0004
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261210_0005"
down_revision: str | None = "20261210_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RLS_TENANT_EXPRESSION = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
TABLES = (
    "topology_services",
    "topology_service_resources",
    "topology_dependencies",
    "change_events",
)
ORIGIN_CHECK = "origin IN ('declared', 'imported', 'observed', 'inferred')"


def _uuid(name: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "topology_services",
        sa.Column("service_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("owner", sa.String(160), nullable=True),
        sa.Column("criticality", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "service_id", name="uq_topology_services_tenant_id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_topology_services_tenant_name"),
    )
    op.create_table(
        "topology_service_resources",
        _uuid("tenant_id"),
        _uuid("service_id"),
        _uuid("resource_id"),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint(
            "tenant_id", "service_id", "resource_id", "valid_from", name="pk_topology_links"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "service_id"],
            ["topology_services.tenant_id", "topology_services.service_id"],
            ondelete="CASCADE",
            name="fk_topology_links_service",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "resource_id"],
            ["resources.tenant_id", "resources.resource_id"],
            ondelete="CASCADE",
            name="fk_topology_links_resource",
        ),
        sa.CheckConstraint(ORIGIN_CHECK, name="ck_topology_links_origin"),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from", name="ck_topology_links_validity"
        ),
    )
    op.create_index(
        "ix_topology_links_resource", "topology_service_resources", ["tenant_id", "resource_id"]
    )
    op.create_table(
        "topology_dependencies",
        sa.Column("dependency_id", postgresql.UUID(as_uuid=True), primary_key=True),
        _uuid("tenant_id"),
        _uuid("from_service_id"),
        _uuid("to_service_id"),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "from_service_id"],
            ["topology_services.tenant_id", "topology_services.service_id"],
            ondelete="CASCADE",
            name="fk_topology_dependencies_from",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "to_service_id"],
            ["topology_services.tenant_id", "topology_services.service_id"],
            ondelete="CASCADE",
            name="fk_topology_dependencies_to",
        ),
        sa.CheckConstraint(ORIGIN_CHECK, name="ck_topology_dependencies_origin"),
        sa.CheckConstraint(
            "kind IN ('calls', 'reads', 'writes', 'queues', 'runs_on')",
            name="ck_topology_dependencies_kind",
        ),
        sa.CheckConstraint(
            "from_service_id <> to_service_id", name="ck_topology_dependencies_no_self"
        ),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from", name="ck_topology_dependencies_validity"
        ),
    )
    op.create_index(
        "ix_topology_dependencies_from", "topology_dependencies", ["tenant_id", "from_service_id"]
    )
    op.create_index(
        "ix_topology_dependencies_to", "topology_dependencies", ["tenant_id", "to_service_id"]
    )
    op.create_table(
        "change_events",
        sa.Column("change_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("source_change_id", sa.String(256), nullable=False),
        _uuid("service_id", nullable=True),
        _uuid("resource_id", nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("author", sa.String(160), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id", "source", "source_change_id", name="uq_change_events_source"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "service_id"],
            ["topology_services.tenant_id", "topology_services.service_id"],
            ondelete="SET NULL (service_id)",
            name="fk_change_events_service",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "resource_id"],
            ["resources.tenant_id", "resources.resource_id"],
            ondelete="SET NULL (resource_id)",
            name="fk_change_events_resource",
        ),
        sa.CheckConstraint(
            "kind IN ('deploy', 'config', 'infra', 'feature_flag', 'maintenance')",
            name="ck_change_events_kind",
        ),
    )
    op.create_index("ix_change_events_time", "change_events", ["tenant_id", "occurred_at"])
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
    op.drop_index("ix_change_events_time", table_name="change_events")
    op.drop_table("change_events")
    op.drop_index("ix_topology_dependencies_to", table_name="topology_dependencies")
    op.drop_index("ix_topology_dependencies_from", table_name="topology_dependencies")
    op.drop_table("topology_dependencies")
    op.drop_index("ix_topology_links_resource", table_name="topology_service_resources")
    op.drop_table("topology_service_resources")
    op.drop_table("topology_services")

"""Versioned, ACL-scoped runbooks with reviewed publication.

Revision ID: 20261210_0004
Revises: 20261210_0003
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261210_0004"
down_revision: str | None = "20261210_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RLS_TENANT_EXPRESSION = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
TABLE = "knowledge_runbooks"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("runbook_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("slug", sa.String(96), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("tags", postgresql.ARRAY(sa.String(64)), nullable=False),
        sa.Column("allowed_roles", postgresql.ARRAY(sa.String(64)), nullable=False),
        sa.Column("author", sa.String(128), nullable=False),
        sa.Column("reviewer", sa.String(128), nullable=True),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "search",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('simple', title || ' ' || body)", persisted=True),
        ),
        sa.UniqueConstraint("tenant_id", "slug", "version", name="uq_knowledge_runbooks_version"),
        sa.CheckConstraint("version >= 1", name="ck_knowledge_runbooks_version"),
        sa.CheckConstraint(
            "kind IN ('investigation', 'action')", name="ck_knowledge_runbooks_kind"
        ),
        sa.CheckConstraint(
            "status IN ('in_review', 'published', 'deprecated', 'rejected')",
            name="ck_knowledge_runbooks_status",
        ),
        sa.CheckConstraint(
            "status NOT IN ('published', 'deprecated') OR "
            "(reviewer IS NOT NULL AND reviewer <> author AND published_at IS NOT NULL)",
            name="ck_knowledge_runbooks_reviewed",
        ),
        sa.CheckConstraint(
            "cardinality(allowed_roles) >= 1", name="ck_knowledge_runbooks_acl_not_empty"
        ),
    )
    op.create_index("ix_knowledge_runbooks_search", TABLE, ["search"], postgresql_using="gin")
    op.create_index("ix_knowledge_runbooks_tenant_status", TABLE, ["tenant_id", "status"])
    op.execute(sa.text(f'ALTER TABLE "{TABLE}" ENABLE ROW LEVEL SECURITY'))
    op.execute(sa.text(f'ALTER TABLE "{TABLE}" FORCE ROW LEVEL SECURITY'))
    op.execute(
        sa.text(
            f'CREATE POLICY "{TABLE}_tenant_isolation" ON "{TABLE}" '
            f"USING ({RLS_TENANT_EXPRESSION}) WITH CHECK ({RLS_TENANT_EXPRESSION})"
        )
    )


def downgrade() -> None:
    op.execute(sa.text(f'DROP POLICY IF EXISTS "{TABLE}_tenant_isolation" ON "{TABLE}"'))
    op.drop_index("ix_knowledge_runbooks_tenant_status", table_name=TABLE)
    op.drop_index("ix_knowledge_runbooks_search", table_name=TABLE)
    op.drop_table(TABLE)

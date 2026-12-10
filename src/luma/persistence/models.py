"""SQLAlchemy rows. Domain behavior remains in ``luma.domain``."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class TenantRow(Base):
    __tablename__ = "tenants"

    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    slug: Mapped[str] = mapped_column(String(63), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    policy_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ResourceRow(Base):
    __tablename__ = "resources"
    __table_args__ = (
        UniqueConstraint("tenant_id", "resource_id", name="uq_resources_tenant_resource"),
    )

    resource_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(32))
    external_id: Mapped[str] = mapped_column(String(256))
    name: Mapped[str] = mapped_column(String(160))
    environment: Mapped[str] = mapped_column(String(32))
    owner: Mapped[str | None] = mapped_column(String(160))
    criticality: Mapped[str] = mapped_column(String(32))
    tags: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)


class EventRow(Base):
    __tablename__ = "events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "resource_id"],
            ["resources.tenant_id", "resources.resource_id"],
            name="fk_events_tenant_resource",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "tenant_id",
            "source",
            "source_event_id",
            name="uq_events_source_identity",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "investigation_id"],
            ["investigations.tenant_id", "investigations.investigation_id"],
            name="fk_events_tenant_investigation",
            ondelete="SET NULL (investigation_id)",
        ),
        Index("ix_events_tenant_occurred", "tenant_id", "occurred_at"),
    )

    event_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source: Mapped[str] = mapped_column(String(32))
    source_event_id: Mapped[str] = mapped_column(String(256))
    resource_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    severity: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(512))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    labels: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)
    investigation_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))


class InvestigationRow(Base):
    __tablename__ = "investigations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "resource_id"],
            ["resources.tenant_id", "resources.resource_id"],
            name="fk_investigations_tenant_resource",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "tenant_id",
            "investigation_id",
            name="uq_investigations_tenant_investigation",
        ),
        Index("ix_investigations_tenant_state", "tenant_id", "state"),
    )

    investigation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    incident_id: Mapped[str | None] = mapped_column(String(256))
    resource_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(String(32))
    policy_snapshot: Mapped[str] = mapped_column(String(128))
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    model_version: Mapped[str | None] = mapped_column(String(128))
    budget: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EvidenceRow(Base):
    __tablename__ = "evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "resource_id"],
            ["resources.tenant_id", "resources.resource_id"],
            name="fk_evidence_tenant_resource",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "investigation_id"],
            ["investigations.tenant_id", "investigations.investigation_id"],
            name="fk_evidence_tenant_investigation",
            ondelete="CASCADE",
        ),
        Index("ix_evidence_tenant_investigation", "tenant_id", "investigation_id"),
        Index("ix_evidence_tenant_fingerprint", "tenant_id", "query_fingerprint"),
    )

    evidence_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    investigation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    resource_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source: Mapped[str] = mapped_column(String(32))
    query_fingerprint: Mapped[str] = mapped_column(String(64))
    interval_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    interval_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    result_hash: Mapped[str] = mapped_column(String(64))
    quality: Mapped[str] = mapped_column(String(32))
    redaction: Mapped[str] = mapped_column(String(32))
    sensitivity: Mapped[str] = mapped_column(String(32))
    source_ref: Mapped[str] = mapped_column(String(512))
    summary: Mapped[str] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(String(64))
    statistics: Mapped[dict[str, object] | None] = mapped_column(JSONB)


class HypothesisRow(Base):
    __tablename__ = "hypotheses"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "investigation_id"],
            ["investigations.tenant_id", "investigations.investigation_id"],
            name="fk_hypotheses_tenant_investigation",
            ondelete="CASCADE",
        ),
        Index("ix_hypotheses_tenant_investigation", "tenant_id", "investigation_id"),
    )

    hypothesis_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    investigation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    claim: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32))
    confidence: Mapped[str] = mapped_column(String(32))
    supports: Mapped[list[UUID]] = mapped_column(ARRAY(PG_UUID(as_uuid=True)), default=list)
    refutes: Mapped[list[UUID]] = mapped_column(ARRAY(PG_UUID(as_uuid=True)), default=list)
    missing: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    reasoning_summary: Mapped[str] = mapped_column(Text)


class QueueJobRow(Base):
    __tablename__ = "investigation_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "investigation_id"],
            ["investigations.tenant_id", "investigations.investigation_id"],
            name="fk_jobs_tenant_investigation",
            ondelete="CASCADE",
        ),
        UniqueConstraint("tenant_id", "investigation_id", name="uq_jobs_investigation"),
        Index("ix_jobs_claim", "tenant_id", "state", "available_at"),
    )

    job_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    investigation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(String(32))
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CheckpointRow(Base):
    __tablename__ = "investigation_checkpoints"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "investigation_id"],
            ["investigations.tenant_id", "investigations.investigation_id"],
            name="fk_checkpoints_tenant_investigation",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "tenant_id",
            "investigation_id",
            "sequence",
            name="uq_checkpoints_sequence",
        ),
        Index(
            "ix_checkpoints_latest",
            "tenant_id",
            "investigation_id",
            "sequence",
        ),
    )

    checkpoint_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    investigation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer)
    state: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IngestIntegrationRow(Base):
    __tablename__ = "ingest_integrations"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "integration_id",
            name="uq_ingest_integrations_tenant_integration",
        ),
    )

    integration_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
        nullable=False,
    )
    source: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(160))
    secret_ref: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IngestNonceRow(Base):
    __tablename__ = "ingest_nonces"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["ingest_integrations.tenant_id", "ingest_integrations.integration_id"],
            name="fk_ingest_nonces_tenant_integration",
            ondelete="CASCADE",
        ),
        Index("ix_ingest_nonces_received", "tenant_id", "received_at"),
    )

    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    integration_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(128), primary_key=True)
    body_sha256: Mapped[str] = mapped_column(String(64))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KnowledgeRunbookRow(Base):
    """The generated ``search`` tsvector column is maintained by PostgreSQL and not mapped."""

    __tablename__ = "knowledge_runbooks"
    __table_args__ = (
        UniqueConstraint("tenant_id", "slug", "version", name="uq_knowledge_runbooks_version"),
        Index("ix_knowledge_runbooks_tenant_status", "tenant_id", "status"),
    )

    runbook_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String(96), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(64)), nullable=False)
    allowed_roles: Mapped[list[str]] = mapped_column(ARRAY(String(64)), nullable=False)
    author: Mapped[str] = mapped_column(String(128), nullable=False)
    reviewer: Mapped[str | None] = mapped_column(String(128))
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TopologyServiceRow(Base):
    __tablename__ = "topology_services"
    __table_args__ = (
        UniqueConstraint("tenant_id", "service_id", name="uq_topology_services_tenant_id"),
        UniqueConstraint("tenant_id", "name", name="uq_topology_services_tenant_name"),
    )

    service_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    owner: Mapped[str | None] = mapped_column(String(160))
    criticality: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TopologyLinkRow(Base):
    __tablename__ = "topology_service_resources"

    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    service_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    resource_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TopologyDependencyRow(Base):
    __tablename__ = "topology_dependencies"

    dependency_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    from_service_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    to_service_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ChangeEventRow(Base):
    __tablename__ = "change_events"

    change_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_change_id: Mapped[str] = mapped_column(String(256), nullable=False)
    service_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    resource_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    author: Mapped[str | None] = mapped_column(String(160))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class InvestigationTransitionRow(Base):
    __tablename__ = "investigation_transitions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "investigation_id"],
            ["investigations.tenant_id", "investigations.investigation_id"],
            name="fk_transitions_investigation",
            ondelete="CASCADE",
        ),
        Index("ix_transitions_investigation", "tenant_id", "investigation_id", "at"),
    )

    transition_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    investigation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    to_state: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(128))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InvestigationFeedbackRow(Base):
    __tablename__ = "investigation_feedback"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "investigation_id"],
            ["investigations.tenant_id", "investigations.investigation_id"],
            name="fk_feedback_investigation",
            ondelete="CASCADE",
        ),
        Index("ix_feedback_investigation", "tenant_id", "investigation_id", "created_at"),
    )

    feedback_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    investigation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    author: Mapped[str] = mapped_column(String(128))
    verdict: Mapped[str] = mapped_column(String(32))
    actual_cause: Mapped[str | None] = mapped_column(String(2000))
    action_taken: Mapped[str | None] = mapped_column(String(2000))
    outcome: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# -- T20: modes, work sessions, versioned artifacts and the maturity trail -------------------


class WorkSessionRow(Base):
    __tablename__ = "work_sessions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "session_id", name="uq_work_sessions_tenant_id"),
        Index("ix_work_sessions_tenant_created", "tenant_id", "created_at"),
    )

    session_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False
    )
    mode: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(160))
    service_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    state: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ArtifactRow(Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "artifact_id", name="uq_artifacts_tenant_id"),
        UniqueConstraint("tenant_id", "session_id", "name", name="uq_artifacts_session_name"),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["work_sessions.tenant_id", "work_sessions.session_id"],
            name="fk_artifacts_session",
            ondelete="CASCADE",
        ),
    )

    artifact_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    session_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(48))
    name: Mapped[str] = mapped_column(String(160))
    media_type: Mapped[str] = mapped_column(String(48))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ArtifactVersionRow(Base):
    __tablename__ = "artifact_versions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "artifact_id", "version", name="uq_artifact_versions"),
        ForeignKeyConstraint(
            ["tenant_id", "artifact_id"],
            ["artifacts.tenant_id", "artifacts.artifact_id"],
            name="fk_artifact_versions_artifact",
            ondelete="CASCADE",
        ),
    )

    version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    artifact_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    sources: Mapped[list[str]] = mapped_column(JSONB)
    gaps: Mapped[list[str]] = mapped_column(JSONB)
    author: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16))
    reviewed_by: Mapped[str | None] = mapped_column(String(128))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MaturityStageRow(Base):
    __tablename__ = "maturity_stages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "service_id"],
            ["topology_services.tenant_id", "topology_services.service_id"],
            name="fk_maturity_service",
            ondelete="CASCADE",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    service_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    stage: Mapped[str] = mapped_column(String(32), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(String(2000))
    evidence: Mapped[list[str]] = mapped_column(JSONB)
    updated_by: Mapped[str] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# -- T28: action controller ----------------------------------------------------------------------


class ActionPlanRow(Base):
    __tablename__ = "action_plans"

    plan_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    resource_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    investigation_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(48))
    params: Mapped[dict[str, object]] = mapped_column(JSONB)
    reason: Mapped[str] = mapped_column(String(600))
    risk: Mapped[str] = mapped_column(String(16))
    plan_hash: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16))
    executor: Mapped[str] = mapped_column(String(32))
    dry_run: Mapped[dict[str, object]] = mapped_column(JSONB)
    result: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    proposed_by: Mapped[str] = mapped_column(String(128))
    approved_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ActionEventRow(Base):
    __tablename__ = "action_events"

    event_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    plan_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True))
    kind: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(128))
    detail: Mapped[str] = mapped_column(String(400))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

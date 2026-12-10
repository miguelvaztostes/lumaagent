"""Tenant-scoped repositories and durable orchestration state."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from luma.domain import (
    ConfidenceLevel,
    Criticality,
    Environment,
    Event,
    EventSeverity,
    EventState,
    Evidence,
    EvidenceQuality,
    Hypothesis,
    HypothesisStatus,
    Investigation,
    InvestigationBudget,
    InvestigationState,
    RedactionLevel,
    Resource,
    Sensitivity,
    Tenant,
    TenantStatus,
    ensure_tenant_scope,
)
from luma.domain.isolation import TenantScoped
from luma.persistence.models import (
    CheckpointRow,
    EventRow,
    EvidenceRow,
    HypothesisRow,
    InvestigationRow,
    QueueJobRow,
    ResourceRow,
    TenantRow,
)


class ScopedRepository:
    """Common defense-in-depth check in addition to PostgreSQL RLS."""

    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self._session = session
        self._tenant_id = tenant_id

    def _ensure_scope(self, record: TenantScoped) -> None:
        ensure_tenant_scope(self._tenant_id, record)


class TenantRepository(ScopedRepository):
    def add(self, tenant: Tenant) -> None:
        self._ensure_scope(tenant)
        self._session.add(
            TenantRow(
                tenant_id=tenant.tenant_id,
                slug=tenant.slug,
                name=tenant.name,
                policy_version=tenant.policy_version,
                status=tenant.status.value,
                created_at=tenant.created_at,
            )
        )
        self._session.flush()

    def get(self, tenant_id: UUID) -> Tenant | None:
        row = self._session.scalar(
            select(TenantRow).where(
                TenantRow.tenant_id == tenant_id,
                TenantRow.tenant_id == self._tenant_id,
            )
        )
        if row is None:
            return None
        return Tenant(
            tenant_id=row.tenant_id,
            slug=row.slug,
            name=row.name,
            policy_version=row.policy_version,
            status=TenantStatus(row.status),
            created_at=row.created_at,
        )


class ResourceRepository(ScopedRepository):
    def add(self, resource: Resource) -> None:
        self._ensure_scope(resource)
        self._session.add(
            ResourceRow(
                resource_id=resource.resource_id,
                tenant_id=resource.tenant_id,
                provider=resource.provider,
                external_id=resource.external_id,
                name=resource.name,
                environment=resource.environment.value,
                owner=resource.owner,
                criticality=resource.criticality.value,
                tags=dict(resource.tags),
            )
        )
        self._session.flush()

    def get(self, resource_id: UUID) -> Resource | None:
        row = self._session.scalar(
            select(ResourceRow).where(
                ResourceRow.resource_id == resource_id,
                ResourceRow.tenant_id == self._tenant_id,
            )
        )
        if row is None:
            return None
        return Resource(
            tenant_id=row.tenant_id,
            resource_id=row.resource_id,
            provider=row.provider,
            external_id=row.external_id,
            name=row.name,
            environment=Environment(row.environment),
            owner=row.owner,
            criticality=Criticality(row.criticality),
            tags=dict(row.tags),
        )


class EventRepository(ScopedRepository):
    def add(self, event: Event) -> None:
        self._ensure_scope(event)
        self._session.add(
            EventRow(
                event_id=event.event_id,
                tenant_id=event.tenant_id,
                source=event.source,
                source_event_id=event.source_event_id,
                resource_id=event.resource_id,
                severity=event.severity.value,
                state=event.state.value,
                title=event.title,
                occurred_at=event.occurred_at,
                received_at=event.received_at,
                labels=dict(event.labels),
            )
        )
        self._session.flush()

    def get(self, event_id: UUID) -> Event | None:
        row = self._session.scalar(
            select(EventRow).where(
                EventRow.event_id == event_id,
                EventRow.tenant_id == self._tenant_id,
            )
        )
        if row is None:
            return None
        return Event(
            tenant_id=row.tenant_id,
            event_id=row.event_id,
            source=row.source,
            source_event_id=row.source_event_id,
            resource_id=row.resource_id,
            severity=EventSeverity(row.severity),
            state=EventState(row.state),
            title=row.title,
            occurred_at=row.occurred_at,
            received_at=row.received_at,
            labels=dict(row.labels),
        )


def _budget_to_json(budget: InvestigationBudget) -> dict[str, object]:
    return {
        "max_rounds": budget.max_rounds,
        "max_tool_calls": budget.max_tool_calls,
        "timeout_seconds": budget.timeout_seconds,
        "max_tokens": budget.max_tokens,
        "max_cost_usd": str(budget.max_cost_usd) if budget.max_cost_usd is not None else None,
    }


def _budget_from_json(data: dict[str, object]) -> InvestigationBudget:
    values = dict(data)
    cost = values.get("max_cost_usd")
    if isinstance(cost, str):
        values["max_cost_usd"] = Decimal(cost)
    return InvestigationBudget.model_validate(values)


class InvestigationRepository(ScopedRepository):
    def add(self, investigation: Investigation) -> None:
        self._ensure_scope(investigation)
        self._session.add(
            InvestigationRow(
                investigation_id=investigation.investigation_id,
                tenant_id=investigation.tenant_id,
                incident_id=investigation.incident_id,
                resource_id=investigation.resource_id,
                state=investigation.state.value,
                policy_snapshot=investigation.policy_snapshot,
                deadline=investigation.deadline,
                model_version=investigation.model_version,
                budget=_budget_to_json(investigation.budget),
                created_at=investigation.created_at,
                updated_at=investigation.updated_at,
            )
        )
        self._session.flush()

    def get(self, investigation_id: UUID) -> Investigation | None:
        row = self._session.scalar(
            select(InvestigationRow).where(
                InvestigationRow.investigation_id == investigation_id,
                InvestigationRow.tenant_id == self._tenant_id,
            )
        )
        if row is None:
            return None
        return Investigation(
            tenant_id=row.tenant_id,
            investigation_id=row.investigation_id,
            incident_id=row.incident_id,
            resource_id=row.resource_id,
            state=InvestigationState(row.state),
            policy_snapshot=row.policy_snapshot,
            deadline=row.deadline,
            model_version=row.model_version,
            budget=_budget_from_json(row.budget),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )


class EvidenceRepository(ScopedRepository):
    def add(self, evidence: Evidence) -> None:
        self._ensure_scope(evidence)
        self._session.add(
            EvidenceRow(
                evidence_id=evidence.evidence_id,
                tenant_id=evidence.tenant_id,
                investigation_id=evidence.investigation_id,
                resource_id=evidence.resource_id,
                source=evidence.source,
                query_fingerprint=evidence.query_fingerprint,
                interval_start=evidence.interval_start,
                interval_end=evidence.interval_end,
                retrieved_at=evidence.retrieved_at,
                result_hash=evidence.result_hash,
                quality=evidence.quality.value,
                redaction=evidence.redaction.value,
                sensitivity=evidence.sensitivity.value,
                source_ref=evidence.source_ref,
                summary=evidence.summary,
                unit=evidence.unit,
            )
        )
        self._session.flush()

    def list_for_investigation(self, investigation_id: UUID) -> list[Evidence]:
        rows = self._session.scalars(
            select(EvidenceRow)
            .where(
                EvidenceRow.investigation_id == investigation_id,
                EvidenceRow.tenant_id == self._tenant_id,
            )
            .order_by(EvidenceRow.retrieved_at, EvidenceRow.evidence_id)
        ).all()
        return [
            Evidence(
                tenant_id=row.tenant_id,
                evidence_id=row.evidence_id,
                investigation_id=row.investigation_id,
                resource_id=row.resource_id,
                source=row.source,
                query_fingerprint=row.query_fingerprint,
                interval_start=row.interval_start,
                interval_end=row.interval_end,
                retrieved_at=row.retrieved_at,
                result_hash=row.result_hash,
                quality=EvidenceQuality(row.quality),
                redaction=RedactionLevel(row.redaction),
                sensitivity=Sensitivity(row.sensitivity),
                source_ref=row.source_ref,
                summary=row.summary,
                unit=row.unit,
            )
            for row in rows
        ]


class HypothesisRepository(ScopedRepository):
    def add(self, hypothesis: Hypothesis) -> None:
        self._ensure_scope(hypothesis)
        self._session.add(
            HypothesisRow(
                hypothesis_id=hypothesis.hypothesis_id,
                tenant_id=hypothesis.tenant_id,
                investigation_id=hypothesis.investigation_id,
                claim=hypothesis.claim,
                status=hypothesis.status.value,
                confidence=hypothesis.confidence.value,
                supports=list(hypothesis.supports),
                refutes=list(hypothesis.refutes),
                missing=list(hypothesis.missing),
                reasoning_summary=hypothesis.reasoning_summary,
            )
        )
        self._session.flush()

    def list_for_investigation(self, investigation_id: UUID) -> list[Hypothesis]:
        rows = self._session.scalars(
            select(HypothesisRow)
            .where(
                HypothesisRow.investigation_id == investigation_id,
                HypothesisRow.tenant_id == self._tenant_id,
            )
            .order_by(HypothesisRow.hypothesis_id)
        ).all()
        return [
            Hypothesis(
                tenant_id=row.tenant_id,
                hypothesis_id=row.hypothesis_id,
                investigation_id=row.investigation_id,
                claim=row.claim,
                status=HypothesisStatus(row.status),
                confidence=ConfidenceLevel(row.confidence),
                supports=tuple(row.supports),
                refutes=tuple(row.refutes),
                missing=tuple(row.missing),
                reasoning_summary=row.reasoning_summary,
            )
            for row in rows
        ]


@dataclass(frozen=True, slots=True)
class CheckpointRecord:
    checkpoint_id: UUID
    investigation_id: UUID
    sequence: int
    state: dict[str, object]
    created_at: datetime


class CheckpointRepository(ScopedRepository):
    def save(
        self,
        investigation_id: UUID,
        sequence: int,
        state: dict[str, object],
        *,
        created_at: datetime | None = None,
    ) -> CheckpointRecord:
        if sequence < 0:
            raise ValueError("checkpoint sequence cannot be negative")
        checkpoint = CheckpointRecord(
            checkpoint_id=uuid4(),
            investigation_id=investigation_id,
            sequence=sequence,
            state=dict(state),
            created_at=created_at or datetime.now(UTC),
        )
        self._session.add(
            CheckpointRow(
                checkpoint_id=checkpoint.checkpoint_id,
                tenant_id=self._tenant_id,
                investigation_id=checkpoint.investigation_id,
                sequence=checkpoint.sequence,
                state=checkpoint.state,
                created_at=checkpoint.created_at,
            )
        )
        self._session.flush()
        return checkpoint

    def latest(self, investigation_id: UUID) -> CheckpointRecord | None:
        row = self._session.scalar(
            select(CheckpointRow)
            .where(
                CheckpointRow.investigation_id == investigation_id,
                CheckpointRow.tenant_id == self._tenant_id,
            )
            .order_by(CheckpointRow.sequence.desc())
            .limit(1)
        )
        if row is None:
            return None
        return CheckpointRecord(
            checkpoint_id=row.checkpoint_id,
            investigation_id=row.investigation_id,
            sequence=row.sequence,
            state=dict(row.state),
            created_at=row.created_at,
        )


@dataclass(frozen=True, slots=True)
class Lease:
    job_id: UUID
    investigation_id: UUID
    worker_id: str
    attempts: int
    expires_at: datetime


class QueueRepository(ScopedRepository):
    def enqueue(
        self,
        investigation_id: UUID,
        *,
        available_at: datetime | None = None,
    ) -> UUID:
        now = datetime.now(UTC)
        job_id = uuid4()
        statement = (
            insert(QueueJobRow)
            .values(
                job_id=job_id,
                tenant_id=self._tenant_id,
                investigation_id=investigation_id,
                state="queued",
                available_at=available_at or now,
                lease_owner=None,
                lease_expires_at=None,
                attempts=0,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(
                index_elements=[QueueJobRow.tenant_id, QueueJobRow.investigation_id]
            )
            .returning(QueueJobRow.job_id)
        )
        inserted = self._session.execute(statement).scalar_one_or_none()
        if inserted is not None:
            return inserted
        existing = self._session.scalar(
            select(QueueJobRow.job_id).where(
                QueueJobRow.tenant_id == self._tenant_id,
                QueueJobRow.investigation_id == investigation_id,
            )
        )
        if existing is None:
            raise RuntimeError("idempotent queue insert did not return an existing job")
        return existing

    def lease_next(
        self,
        worker_id: str,
        *,
        now: datetime | None = None,
        lease_for: timedelta = timedelta(seconds=30),
    ) -> Lease | None:
        current = now or datetime.now(UTC)
        row = self._session.scalar(
            select(QueueJobRow)
            .where(
                QueueJobRow.tenant_id == self._tenant_id,
                QueueJobRow.available_at <= current,
                or_(
                    QueueJobRow.state == "queued",
                    and_(
                        QueueJobRow.state == "leased",
                        QueueJobRow.lease_expires_at <= current,
                    ),
                ),
            )
            .order_by(QueueJobRow.available_at, QueueJobRow.created_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if row is None:
            return None
        expires_at = current + lease_for
        row.state = "leased"
        row.lease_owner = worker_id
        row.lease_expires_at = expires_at
        row.attempts += 1
        row.updated_at = current
        self._session.flush()
        return Lease(
            job_id=row.job_id,
            investigation_id=row.investigation_id,
            worker_id=worker_id,
            attempts=row.attempts,
            expires_at=expires_at,
        )

    def complete(self, job_id: UUID, worker_id: str, *, now: datetime | None = None) -> bool:
        row = self._session.scalar(
            select(QueueJobRow)
            .where(
                QueueJobRow.job_id == job_id,
                QueueJobRow.tenant_id == self._tenant_id,
                QueueJobRow.state == "leased",
                QueueJobRow.lease_owner == worker_id,
            )
            .with_for_update()
        )
        if row is None:
            return False
        row.state = "completed"
        row.lease_expires_at = None
        row.updated_at = now or datetime.now(UTC)
        self._session.flush()
        return True

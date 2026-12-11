"""Workspace read model and human actions on investigations.

- Every call takes a ``Principal`` already authenticated server-side; the tenant comes only from
  it. IDs from another tenant behave exactly like IDs that do not exist.
- Reads need ``viewer``; creating, cancelling and feedback need ``responder``.
- Views carry summaries and identifiers, never raw connector data or model reasoning.
- Feedback is append-only, only for finished investigations, and free text is redacted.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID, uuid4

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from luma.domain import (
    Evidence,
    Hypothesis,
    Investigation,
    InvestigationBudget,
    InvestigationState,
    TenantStatus,
)
from luma.domain.base import AwareDateTime, DomainModel
from luma.evidence.redaction import redact
from luma.investigation.states import TERMINAL, allowed_targets, sources_for
from luma.persistence import (
    CheckpointRepository,
    EvidenceRepository,
    HypothesisRepository,
    InvestigationRepository,
    QueueRepository,
    ResourceRepository,
    TenantRepository,
    tenant_transaction,
)
from luma.persistence.models import EventRow, InvestigationFeedbackRow

MAX_LIST = 100


class Role(StrEnum):
    VIEWER = "viewer"
    RESPONDER = "responder"


IMPLIED_ROLES: dict[Role, frozenset[Role]] = {
    Role.VIEWER: frozenset({Role.VIEWER}),
    Role.RESPONDER: frozenset({Role.VIEWER, Role.RESPONDER}),
}


class Principal(DomainModel):
    tenant_id: UUID
    subject: Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.@:\-]+$")]
    roles: frozenset[Role]

    def has(self, role: Role) -> bool:
        return any(role in IMPLIED_ROLES[granted] for granted in self.roles)


class Verdict(StrEnum):
    CONFIRMED = "confirmed"
    PARTIALLY_CORRECT = "partially_correct"
    INCORRECT = "incorrect"
    FALSE_POSITIVE = "false_positive"


class Outcome(StrEnum):
    RESOLVED = "resolved"
    MITIGATED = "mitigated"
    UNRESOLVED = "unresolved"
    UNKNOWN = "unknown"


FeedbackText = Annotated[str, Field(min_length=1, max_length=2_000)]


class FeedbackInput(DomainModel):
    verdict: Verdict
    outcome: Outcome = Outcome.UNKNOWN
    actual_cause: FeedbackText | None = None
    action_taken: FeedbackText | None = None


class Feedback(DomainModel):
    feedback_id: UUID
    investigation_id: UUID
    author: str
    verdict: Verdict
    outcome: Outcome
    actual_cause: str | None
    action_taken: str | None
    created_at: AwareDateTime


class TimelineKind(StrEnum):
    EVENT = "event"
    STATE = "state"
    EVIDENCE = "evidence"
    FEEDBACK = "feedback"


class TimelineEntry(DomainModel):
    at: AwareDateTime
    kind: TimelineKind
    title: Annotated[str, Field(max_length=600)]
    actor: str | None = None
    ref: UUID | None = None


class InvestigationSummary(DomainModel):
    investigation_id: UUID
    resource_id: UUID
    resource_name: str | None
    state: InvestigationState
    incident_id: str | None
    created_at: AwareDateTime
    updated_at: AwareDateTime


class EvidenceView(DomainModel):
    evidence_id: UUID
    source: str
    source_ref: str
    quality: str
    redaction: str
    interval_start: AwareDateTime
    interval_end: AwareDateTime
    retrieved_at: AwareDateTime
    summary: str
    unit: str | None
    statistics: dict[str, Any] | None = None


class HypothesisView(DomainModel):
    hypothesis_id: UUID
    claim: str
    status: str
    confidence: str
    supports: tuple[UUID, ...]
    refutes: tuple[UUID, ...]
    missing: tuple[str, ...]
    summary: str


class InvestigationDetail(DomainModel):
    summary: InvestigationSummary
    deadline: AwareDateTime
    model_version: str | None
    budget: dict[str, Any]
    rounds_used: int | None
    tool_calls_used: int | None
    stop_reason: str | None
    gaps: tuple[str, ...]
    limitations: tuple[str, ...]
    hypotheses: tuple[HypothesisView, ...]
    feedback: tuple[Feedback, ...]
    can_cancel: bool
    can_give_feedback: bool


class WorkspaceError(Exception):
    """Base class; the API maps subclasses to HTTP statuses."""


class Forbidden(WorkspaceError):
    pass


class NotFound(WorkspaceError):
    pass


class Conflict(WorkspaceError):
    pass


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _hypothesis_view(item: Hypothesis) -> HypothesisView:
    return HypothesisView(
        hypothesis_id=item.hypothesis_id,
        claim=item.claim,
        status=item.status.value,
        confidence=item.confidence.value,
        supports=item.supports,
        refutes=item.refutes,
        missing=item.missing,
        summary=item.reasoning_summary,
    )


def _evidence_view(item: Evidence) -> EvidenceView:
    return EvidenceView(
        evidence_id=item.evidence_id,
        source=item.source,
        source_ref=item.source_ref,
        quality=item.quality.value,
        redaction=item.redaction.value,
        interval_start=item.interval_start,
        interval_end=item.interval_end,
        retrieved_at=item.retrieved_at,
        summary=item.summary,
        unit=item.unit,
        statistics=None if item.statistics is None else item.statistics.model_dump(mode="json"),
    )


def _feedback(row: InvestigationFeedbackRow) -> Feedback:
    return Feedback(
        feedback_id=row.feedback_id,
        investigation_id=row.investigation_id,
        author=row.author,
        verdict=Verdict(row.verdict),
        outcome=Outcome(row.outcome),
        actual_cause=row.actual_cause,
        action_taken=row.action_taken,
        created_at=row.created_at,
    )


def _redacted(text: str | None) -> str | None:
    return None if text is None else redact(text).text[:2_000]


@dataclass(frozen=True)
class _Scope:
    session: Session
    tenant_id: UUID


class WorkspaceService:
    def __init__(
        self,
        factory: sessionmaker[Session],
        *,
        clock: Callable[[], datetime] = _utc_now,
        budget: InvestigationBudget | None = None,
    ) -> None:
        self._factory = factory
        self._clock = clock
        self._budget = budget or InvestigationBudget()

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _require(principal: Principal, role: Role) -> None:
        if not principal.has(role):
            raise Forbidden(role.value)

    @staticmethod
    def _investigation(session: Session, tenant_id: UUID, investigation_id: UUID) -> Investigation:
        found = InvestigationRepository(session, tenant_id).get(investigation_id)
        if found is None:
            raise NotFound("investigation")
        return found

    @staticmethod
    def _summary(session: Session, tenant_id: UUID, item: Investigation) -> InvestigationSummary:
        resource = ResourceRepository(session, tenant_id).get(item.resource_id)
        return InvestigationSummary(
            investigation_id=item.investigation_id,
            resource_id=item.resource_id,
            resource_name=resource.name if resource else None,
            state=item.state,
            incident_id=item.incident_id,
            created_at=item.created_at,
            updated_at=item.updated_at,
        )

    @staticmethod
    def _feedback_rows(session: Session, tenant_id: UUID, investigation_id: UUID) -> list[Feedback]:
        rows = session.scalars(
            select(InvestigationFeedbackRow)
            .where(
                InvestigationFeedbackRow.tenant_id == tenant_id,
                InvestigationFeedbackRow.investigation_id == investigation_id,
            )
            .order_by(InvestigationFeedbackRow.created_at)
        ).all()
        return [_feedback(row) for row in rows]

    # ------------------------------------------------------------------ reads

    def list_investigations(
        self,
        principal: Principal,
        *,
        state: InvestigationState | None = None,
        limit: int = 50,
    ) -> list[InvestigationSummary]:
        self._require(principal, Role.VIEWER)
        tenant_id = principal.tenant_id
        with tenant_transaction(self._factory, tenant_id) as session:
            items = InvestigationRepository(session, tenant_id).list_recent(
                state=state, limit=max(1, min(limit, MAX_LIST))
            )
            return [self._summary(session, tenant_id, item) for item in items]

    def detail(self, principal: Principal, investigation_id: UUID) -> InvestigationDetail:
        self._require(principal, Role.VIEWER)
        tenant_id = principal.tenant_id
        with tenant_transaction(self._factory, tenant_id) as session:
            item = self._investigation(session, tenant_id, investigation_id)
            checkpoint = CheckpointRepository(session, tenant_id).latest(investigation_id)
            state: dict[str, Any] = dict(checkpoint.state) if checkpoint else {}
            hypotheses = HypothesisRepository(session, tenant_id).list_for_investigation(
                investigation_id
            )
            return InvestigationDetail(
                summary=self._summary(session, tenant_id, item),
                deadline=item.deadline,
                model_version=item.model_version,
                budget=item.budget.model_dump(mode="json"),
                rounds_used=state.get("rounds"),
                tool_calls_used=state.get("tool_calls"),
                stop_reason=state.get("stop"),
                gaps=tuple(str(gap) for gap in state.get("gaps", [])),
                limitations=tuple(str(limit) for limit in state.get("limitations", [])),
                hypotheses=tuple(_hypothesis_view(h) for h in hypotheses),
                feedback=tuple(self._feedback_rows(session, tenant_id, investigation_id)),
                can_cancel=InvestigationState.CANCELLED in allowed_targets(item.state),
                can_give_feedback=item.state in TERMINAL,
            )

    def evidence(self, principal: Principal, investigation_id: UUID) -> list[EvidenceView]:
        self._require(principal, Role.VIEWER)
        tenant_id = principal.tenant_id
        with tenant_transaction(self._factory, tenant_id) as session:
            self._investigation(session, tenant_id, investigation_id)
            items = EvidenceRepository(session, tenant_id).list_for_investigation(investigation_id)
            return [_evidence_view(item) for item in items]

    def timeline(self, principal: Principal, investigation_id: UUID) -> list[TimelineEntry]:
        self._require(principal, Role.VIEWER)
        tenant_id = principal.tenant_id
        with tenant_transaction(self._factory, tenant_id) as session:
            self._investigation(session, tenant_id, investigation_id)
            entries: list[TimelineEntry] = []
            events = session.scalars(
                select(EventRow).where(
                    EventRow.tenant_id == tenant_id,
                    EventRow.investigation_id == investigation_id,
                )
            ).all()
            for event in events:
                entries.append(
                    TimelineEntry(
                        at=event.received_at,
                        kind=TimelineKind.EVENT,
                        title=f"{event.severity}: {event.title}"[:600],
                        actor=event.source,
                        ref=event.event_id,
                    )
                )
            for state, actor, at in InvestigationRepository(session, tenant_id).transitions(
                investigation_id
            ):
                entries.append(
                    TimelineEntry(at=at, kind=TimelineKind.STATE, title=state.value, actor=actor)
                )
            for evidence in EvidenceRepository(session, tenant_id).list_for_investigation(
                investigation_id
            ):
                entries.append(
                    TimelineEntry(
                        at=evidence.retrieved_at,
                        kind=TimelineKind.EVIDENCE,
                        title=f"{evidence.source} ({evidence.quality.value}): {evidence.summary}"[
                            :600
                        ],
                        ref=evidence.evidence_id,
                    )
                )
            for feedback in self._feedback_rows(session, tenant_id, investigation_id):
                entries.append(
                    TimelineEntry(
                        at=feedback.created_at,
                        kind=TimelineKind.FEEDBACK,
                        title=f"{feedback.verdict.value} / {feedback.outcome.value}",
                        actor=feedback.author,
                        ref=feedback.feedback_id,
                    )
                )
            order = {kind: index for index, kind in enumerate(TimelineKind)}
            return sorted(entries, key=lambda entry: (entry.at, order[entry.kind]))

    # ------------------------------------------------------------------ actions

    def create(
        self,
        principal: Principal,
        *,
        resource_id: UUID,
        incident_id: str | None = None,
    ) -> InvestigationSummary:
        self._require(principal, Role.RESPONDER)
        tenant_id = principal.tenant_id
        now = self._clock()
        with tenant_transaction(self._factory, tenant_id) as session:
            tenant = TenantRepository(session, tenant_id).get(tenant_id)
            if tenant is None or tenant.status is not TenantStatus.ACTIVE:
                raise Forbidden("tenant")
            if ResourceRepository(session, tenant_id).get(resource_id) is None:
                raise NotFound("resource")
            investigation = Investigation(
                tenant_id=tenant_id,
                investigation_id=uuid4(),
                incident_id=incident_id,
                resource_id=resource_id,
                state=InvestigationState.RECEIVED,
                policy_snapshot=f"tenant-policy-v{tenant.policy_version}",
                deadline=now + timedelta(seconds=self._budget.timeout_seconds),
                budget=self._budget,
                created_at=now,
                updated_at=now,
            )
            InvestigationRepository(session, tenant_id).add(investigation)
            QueueRepository(session, tenant_id).enqueue(
                investigation.investigation_id, available_at=now
            )
            return self._summary(session, tenant_id, investigation)

    def cancel(self, principal: Principal, investigation_id: UUID) -> InvestigationState:
        self._require(principal, Role.RESPONDER)
        tenant_id = principal.tenant_id
        with tenant_transaction(self._factory, tenant_id) as session:
            self._investigation(session, tenant_id, investigation_id)
            moved = InvestigationRepository(session, tenant_id).transition(
                investigation_id,
                InvestigationState.CANCELLED,
                allowed_from=sources_for(InvestigationState.CANCELLED),
                at=self._clock(),
                actor=principal.subject,
            )
            if not moved:
                raise Conflict("investigation is already finished")
            return InvestigationState.CANCELLED

    def give_feedback(
        self, principal: Principal, investigation_id: UUID, data: FeedbackInput
    ) -> Feedback:
        self._require(principal, Role.RESPONDER)
        tenant_id = principal.tenant_id
        with tenant_transaction(self._factory, tenant_id) as session:
            item = self._investigation(session, tenant_id, investigation_id)
            if item.state not in TERMINAL:
                raise Conflict("feedback is accepted only for finished investigations")
            row = InvestigationFeedbackRow(
                feedback_id=uuid4(),
                tenant_id=tenant_id,
                investigation_id=investigation_id,
                author=principal.subject,
                verdict=data.verdict.value,
                actual_cause=_redacted(data.actual_cause),
                action_taken=_redacted(data.action_taken),
                outcome=data.outcome.value,
                created_at=self._clock(),
            )
            session.add(row)
            session.flush()
            return _feedback(row)

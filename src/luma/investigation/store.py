"""Persistence boundary of the investigator.

State moves by compare-and-set, so a cancellation recorded by the API wins over a worker that is
still running. Checkpoints hold a structured summary and evidence IDs, never model reasoning.
"""

import threading
from collections.abc import Iterable
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from luma.domain import Evidence, Hypothesis, InvestigationState
from luma.investigation.states import allowed_targets, check_transition, sources_for
from luma.persistence.database import tenant_transaction
from luma.persistence.repositories import (
    CheckpointRepository,
    EvidenceRepository,
    HypothesisRepository,
    InvestigationRepository,
)


class InvestigationStore(Protocol):
    def state_of(self, tenant_id: UUID, investigation_id: UUID) -> InvestigationState | None: ...

    def transition(
        self,
        tenant_id: UUID,
        investigation_id: UUID,
        target: InvestigationState,
        at: datetime,
        model_version: str | None = None,
    ) -> bool: ...

    def latest_checkpoint(
        self, tenant_id: UUID, investigation_id: UUID
    ) -> tuple[int, dict[str, Any]] | None: ...

    def save_checkpoint(
        self, tenant_id: UUID, investigation_id: UUID, sequence: int, state: dict[str, Any]
    ) -> None: ...

    def record_evidence(self, evidence: Evidence) -> None: ...

    def evidence(
        self, tenant_id: UUID, investigation_id: UUID, ids: Iterable[UUID]
    ) -> list[Evidence]: ...

    def save_hypotheses(self, hypotheses: Iterable[Hypothesis]) -> None: ...


class InMemoryInvestigationStore:
    """Thread-safe store for unit tests and offline runs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.states: dict[tuple[UUID, UUID], InvestigationState] = {}
        self.checkpoints: dict[tuple[UUID, UUID], list[tuple[int, dict[str, Any]]]] = {}
        self.evidence_by_id: dict[tuple[UUID, UUID], Evidence] = {}
        self.hypotheses: list[Hypothesis] = []
        self.transitions: list[tuple[UUID, InvestigationState]] = []

    def register(self, tenant_id: UUID, investigation_id: UUID, state: InvestigationState) -> None:
        with self._lock:
            self.states[(tenant_id, investigation_id)] = state

    def request_cancel(self, tenant_id: UUID, investigation_id: UUID) -> bool:
        with self._lock:
            key = (tenant_id, investigation_id)
            current = self.states.get(key)
            if current is None or InvestigationState.CANCELLED not in allowed_targets(current):
                return False
            self.states[key] = InvestigationState.CANCELLED
            return True

    def state_of(self, tenant_id: UUID, investigation_id: UUID) -> InvestigationState | None:
        with self._lock:
            return self.states.get((tenant_id, investigation_id))

    def transition(
        self,
        tenant_id: UUID,
        investigation_id: UUID,
        target: InvestigationState,
        at: datetime,
        model_version: str | None = None,
    ) -> bool:
        with self._lock:
            key = (tenant_id, investigation_id)
            current = self.states.get(key)
            if current is None or current not in sources_for(target):
                return False
            self.states[key] = target
            self.transitions.append((investigation_id, target))
            return True

    def latest_checkpoint(
        self, tenant_id: UUID, investigation_id: UUID
    ) -> tuple[int, dict[str, Any]] | None:
        with self._lock:
            saved = self.checkpoints.get((tenant_id, investigation_id))
            return saved[-1] if saved else None

    def save_checkpoint(
        self, tenant_id: UUID, investigation_id: UUID, sequence: int, state: dict[str, Any]
    ) -> None:
        with self._lock:
            self.checkpoints.setdefault((tenant_id, investigation_id), []).append(
                (sequence, dict(state))
            )

    def record_evidence(self, evidence: Evidence) -> None:
        with self._lock:
            self.evidence_by_id[(evidence.tenant_id, evidence.evidence_id)] = evidence

    def evidence(
        self, tenant_id: UUID, investigation_id: UUID, ids: Iterable[UUID]
    ) -> list[Evidence]:
        with self._lock:
            found = (self.evidence_by_id.get((tenant_id, evidence_id)) for evidence_id in ids)
            return [e for e in found if e is not None and e.investigation_id == investigation_id]

    def save_hypotheses(self, hypotheses: Iterable[Hypothesis]) -> None:
        with self._lock:
            self.hypotheses.extend(hypotheses)


class PostgresInvestigationStore:
    """Each operation runs in its own tenant-scoped transaction under RLS."""

    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def state_of(self, tenant_id: UUID, investigation_id: UUID) -> InvestigationState | None:
        with tenant_transaction(self._factory, tenant_id) as session:
            return InvestigationRepository(session, tenant_id).state_of(investigation_id)

    def transition(
        self,
        tenant_id: UUID,
        investigation_id: UUID,
        target: InvestigationState,
        at: datetime,
        model_version: str | None = None,
    ) -> bool:
        with tenant_transaction(self._factory, tenant_id) as session:
            return InvestigationRepository(session, tenant_id).transition(
                investigation_id,
                target,
                allowed_from=sources_for(target),
                at=at,
                model_version=model_version,
            )

    def request_cancel(
        self, tenant_id: UUID, investigation_id: UUID, at: datetime, actor: str = "system"
    ) -> bool:
        with tenant_transaction(self._factory, tenant_id) as session:
            return InvestigationRepository(session, tenant_id).transition(
                investigation_id,
                InvestigationState.CANCELLED,
                allowed_from=sources_for(InvestigationState.CANCELLED),
                at=at,
                actor=actor,
            )

    def latest_checkpoint(
        self, tenant_id: UUID, investigation_id: UUID
    ) -> tuple[int, dict[str, Any]] | None:
        with tenant_transaction(self._factory, tenant_id) as session:
            record = CheckpointRepository(session, tenant_id).latest(investigation_id)
            return (record.sequence, dict(record.state)) if record else None

    def save_checkpoint(
        self, tenant_id: UUID, investigation_id: UUID, sequence: int, state: dict[str, Any]
    ) -> None:
        with tenant_transaction(self._factory, tenant_id) as session:
            CheckpointRepository(session, tenant_id).save(investigation_id, sequence, state)

    def record_evidence(self, evidence: Evidence) -> None:
        with tenant_transaction(self._factory, evidence.tenant_id) as session:
            EvidenceRepository(session, evidence.tenant_id).add(evidence)

    def evidence(
        self, tenant_id: UUID, investigation_id: UUID, ids: Iterable[UUID]
    ) -> list[Evidence]:
        with tenant_transaction(self._factory, tenant_id) as session:
            found = EvidenceRepository(session, tenant_id).get_many(list(ids))
            return [e for e in found if e.investigation_id == investigation_id]

    def save_hypotheses(self, hypotheses: Iterable[Hypothesis]) -> None:
        items = list(hypotheses)
        if not items:
            return
        tenant_id = items[0].tenant_id
        with tenant_transaction(self._factory, tenant_id) as session:
            repository = HypothesisRepository(session, tenant_id)
            for hypothesis in items:
                repository.add(hypothesis)


__all__ = [
    "InMemoryInvestigationStore",
    "InvestigationStore",
    "PostgresInvestigationStore",
    "check_transition",
]

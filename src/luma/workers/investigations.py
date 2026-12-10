"""Queue worker that drives investigations with leases.

- A job is leased per tenant under RLS; another worker cannot take it until the lease expires.
- Terminal or vanished investigations just complete their job (idempotent re-delivery).
- A job that keeps failing beyond ``max_attempts`` moves the investigation to ``failed``.
- If the runner crashes, the job is not completed: the lease expires and it is retried, resuming
  from the last checkpoint.
- The optional primary metric comes from the triggering event's ``luma.metric`` label, validated
  against the metric key pattern; it is a hint, never a permission.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from luma.domain import Event, InvestigationState
from luma.investigation import InvestigationInput
from luma.investigation.investigator import InvestigationReport
from luma.investigation.states import TERMINAL, sources_for
from luma.persistence import (
    EventRepository,
    InvestigationRepository,
    QueueRepository,
    ResourceRepository,
    tenant_transaction,
)
from luma.persistence.models import EventRow

METRIC_LABEL = "luma.metric"
METRIC_PATTERN = re.compile(r"^[a-z][a-z0-9_.]{0,63}$")
WORKER_ACTOR = "worker"


class InvestigationRunner(Protocol):
    def run(self, data: InvestigationInput) -> InvestigationReport: ...


@dataclass(frozen=True)
class JobOutcome:
    investigation_id: UUID
    state: InvestigationState | None
    ran: bool


def _utc_now() -> datetime:
    return datetime.now(UTC)


def primary_metric(event: Event | None) -> str | None:
    if event is None:
        return None
    value = event.labels.get(METRIC_LABEL)
    return value if value is not None and METRIC_PATTERN.fullmatch(value) else None


class InvestigationWorker:
    def __init__(
        self,
        factory: sessionmaker[Session],
        runner: InvestigationRunner,
        *,
        worker_id: str,
        lease_for: timedelta = timedelta(minutes=10),
        max_attempts: int = 3,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if not worker_id or len(worker_id) > 128:
            raise ValueError("invalid worker id")
        self._factory = factory
        self._runner = runner
        self._worker_id = worker_id
        self._lease_for = lease_for
        self._max_attempts = max_attempts
        self._clock = clock

    def run_once(self, tenant_id: UUID) -> JobOutcome | None:
        """Lease and process at most one job of the tenant. Returns None when idle."""
        with tenant_transaction(self._factory, tenant_id) as session:
            lease = QueueRepository(session, tenant_id).lease_next(
                self._worker_id, now=self._clock(), lease_for=self._lease_for
            )
        if lease is None:
            return None

        with tenant_transaction(self._factory, tenant_id) as session:
            investigation = InvestigationRepository(session, tenant_id).get(lease.investigation_id)
            resource = (
                ResourceRepository(session, tenant_id).get(investigation.resource_id)
                if investigation is not None
                else None
            )
            event_id = session.scalar(
                select(EventRow.event_id)
                .where(
                    EventRow.tenant_id == tenant_id,
                    EventRow.investigation_id == lease.investigation_id,
                )
                .order_by(EventRow.received_at.desc())
                .limit(1)
            )
            event = EventRepository(session, tenant_id).get(event_id) if event_id else None

        if investigation is None or resource is None:
            self._complete(tenant_id, lease.job_id)
            return JobOutcome(lease.investigation_id, None, ran=False)
        if investigation.state in TERMINAL:
            self._complete(tenant_id, lease.job_id)
            return JobOutcome(lease.investigation_id, investigation.state, ran=False)
        if lease.attempts > self._max_attempts:
            with tenant_transaction(self._factory, tenant_id) as session:
                InvestigationRepository(session, tenant_id).transition(
                    lease.investigation_id,
                    InvestigationState.FAILED,
                    allowed_from=sources_for(InvestigationState.FAILED),
                    at=self._clock(),
                    actor=WORKER_ACTOR,
                )
            self._complete(tenant_id, lease.job_id)
            return JobOutcome(lease.investigation_id, InvestigationState.FAILED, ran=False)

        report = self._runner.run(
            InvestigationInput(
                investigation=investigation,
                resource=resource,
                event=event,
                primary_metric=primary_metric(event),
                principal=WORKER_ACTOR,
            )
        )
        self._complete(tenant_id, lease.job_id)
        return JobOutcome(lease.investigation_id, report.state, ran=True)

    def drain(self, tenant_ids: Iterable[UUID], *, max_jobs: int = 100) -> list[JobOutcome]:
        """Process jobs round-robin across tenants until idle or ``max_jobs`` is reached."""
        outcomes: list[JobOutcome] = []
        pending = list(tenant_ids)
        while pending and len(outcomes) < max_jobs:
            still_busy: list[UUID] = []
            for tenant_id in pending:
                if len(outcomes) >= max_jobs:
                    break
                outcome = self.run_once(tenant_id)
                if outcome is not None:
                    outcomes.append(outcome)
                    still_busy.append(tenant_id)
            pending = still_busy
        return outcomes

    def _complete(self, tenant_id: UUID, job_id: UUID) -> None:
        with tenant_transaction(self._factory, tenant_id) as session:
            QueueRepository(session, tenant_id).complete(job_id, self._worker_id, now=self._clock())

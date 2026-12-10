"""Webhook ingestion flow.

authenticate origin -> verify timestamp/nonce -> resolve tenant server-side -> source schema ->
normalize -> dedup -> persist -> initial investigation -> enqueue -> idempotent result.

Everything after authentication runs in one transaction: a failure leaves no event without its
investigation and job.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from luma.domain import (
    Event,
    EventState,
    Investigation,
    InvestigationBudget,
    InvestigationState,
    TenantStatus,
)
from luma.ingestion.errors import (
    AuthenticationFailed,
    NonceConflict,
    TenantUnavailable,
    UnknownResource,
)
from luma.ingestion.secrets import SecretResolver
from luma.ingestion.signing import TIMESTAMP_TOLERANCE, SignedRequest
from luma.ingestion.sources import parse_and_normalize
from luma.persistence import (
    EventRepository,
    InvestigationRepository,
    NonceOutcome,
    NonceRepository,
    QueueRepository,
    ResourceRepository,
    TenantRepository,
    lookup_integration_for_authentication,
)


@dataclass(frozen=True, slots=True)
class IngestedEvent:
    source_event_id: str
    event_id: UUID
    investigation_id: UUID | None
    duplicate: bool


@dataclass(frozen=True, slots=True)
class IngestionResult:
    integration_id: UUID
    events: tuple[IngestedEvent, ...]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class IngestionService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        secrets: SecretResolver,
        *,
        clock: Callable[[], datetime] = _utc_now,
        budget: InvestigationBudget | None = None,
    ) -> None:
        self._factory = session_factory
        self._secrets = secrets
        self._clock = clock
        self._budget = budget or InvestigationBudget()

    def ingest(self, integration_id: UUID, request: SignedRequest) -> IngestionResult:
        now = self._clock()
        with self._factory() as session, session.begin():
            integration = lookup_integration_for_authentication(session, integration_id)
            if integration is None:
                raise AuthenticationFailed
            secret = self._secrets.resolve(integration.secret_ref)
            if secret is None:
                raise AuthenticationFailed
            request.verify(secret, now)

            # From here on the tenant comes only from the authenticated integration.
            tenant_id = integration.tenant_id
            session.execute(
                text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
                {"tenant_id": str(tenant_id)},
            )
            tenant = TenantRepository(session, tenant_id).get(tenant_id)
            if tenant is None or tenant.status is not TenantStatus.ACTIVE:
                raise TenantUnavailable

            normalized = parse_and_normalize(integration.source, request.body, now)

            assert request.nonce is not None  # guaranteed by verify()
            nonce_outcome = NonceRepository(session, tenant_id).register(
                integration_id, request.nonce, request.body_sha256, now
            )
            if nonce_outcome is NonceOutcome.CONFLICT:
                raise NonceConflict

            resources = ResourceRepository(session, tenant_id)
            events = EventRepository(session, tenant_id)
            investigations = InvestigationRepository(session, tenant_id)
            queue = QueueRepository(session, tenant_id)
            policy_snapshot = f"tenant-policy-v{tenant.policy_version}"

            results: list[IngestedEvent] = []
            for item in normalized:
                resource = resources.find_by_external_identity(
                    item.resource_provider, item.resource_external_id
                )
                if resource is None:
                    raise UnknownResource
                stored = events.add_if_absent(
                    Event(
                        tenant_id=tenant_id,
                        event_id=uuid4(),
                        source=item.source.value,
                        source_event_id=item.source_event_id,
                        resource_id=resource.resource_id,
                        severity=item.severity,
                        state=item.state,
                        title=item.title,
                        occurred_at=item.occurred_at,
                        received_at=now,
                        labels=item.labels,
                    )
                )
                investigation_id = stored.investigation_id
                if stored.created and item.state is EventState.OPEN:
                    investigation_id = uuid4()
                    investigations.add(
                        Investigation(
                            tenant_id=tenant_id,
                            investigation_id=investigation_id,
                            resource_id=resource.resource_id,
                            state=InvestigationState.RECEIVED,
                            policy_snapshot=policy_snapshot,
                            deadline=now + timedelta(seconds=self._budget.timeout_seconds),
                            budget=self._budget,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    queue.enqueue(investigation_id, available_at=now)
                    events.link_investigation(stored.event_id, investigation_id)
                results.append(
                    IngestedEvent(
                        source_event_id=item.source_event_id,
                        event_id=stored.event_id,
                        investigation_id=investigation_id,
                        duplicate=not stored.created,
                    )
                )
            return IngestionResult(integration_id=integration_id, events=tuple(results))

    def purge_expired_nonces(self, tenant_id: UUID) -> int:
        """Housekeeping: nonces older than twice the tolerance can no longer be replayed."""
        cutoff = self._clock() - 2 * TIMESTAMP_TOLERANCE
        with self._factory() as session, session.begin():
            session.execute(
                text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
                {"tenant_id": str(tenant_id)},
            )
            return NonceRepository(session, tenant_id).purge_received_before(cutoff)

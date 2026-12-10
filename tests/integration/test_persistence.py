from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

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
    TenantIsolationError,
    TenantStatus,
)
from luma.persistence import (
    CheckpointRepository,
    EventRepository,
    EvidenceRepository,
    HypothesisRepository,
    InvestigationRepository,
    QueueRepository,
    ResourceRepository,
    TenantRepository,
    build_engine,
    build_session_factory,
    tenant_transaction,
)
from luma.persistence.models import ResourceRow

pytestmark = pytest.mark.integration

TENANT_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
RESOURCE_A = UUID("aaaaaaaa-0000-4000-8000-000000000001")
RESOURCE_B = UUID("bbbbbbbb-0000-4000-8000-000000000001")
INVESTIGATION_A = UUID("aaaaaaaa-0000-4000-8000-000000000002")
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def tenant(tenant_id: UUID, slug: str) -> Tenant:
    return Tenant(
        tenant_id=tenant_id,
        slug=slug,
        name=slug,
        policy_version=1,
        status=TenantStatus.ACTIVE,
        created_at=NOW,
    )


def resource(tenant_id: UUID, resource_id: UUID, name: str) -> Resource:
    return Resource(
        tenant_id=tenant_id,
        resource_id=resource_id,
        provider="zabbix",
        external_id=f"host:{resource_id}",
        name=name,
        environment=Environment.PRODUCTION,
        owner="SRE",
        criticality=Criticality.HIGH,
        tags={"service": "lente"},
    )


def investigation() -> Investigation:
    return Investigation(
        tenant_id=TENANT_A,
        investigation_id=INVESTIGATION_A,
        incident_id="INC-001",
        resource_id=RESOURCE_A,
        state=InvestigationState.RECEIVED,
        policy_snapshot="policy-v1",
        deadline=NOW + timedelta(minutes=3),
        model_version=None,
        budget=InvestigationBudget(max_cost_usd=Decimal("1.25")),
        created_at=NOW,
        updated_at=NOW,
    )


def seed_investigation(factory: sessionmaker[Session]) -> None:
    with tenant_transaction(factory, TENANT_A) as session:
        TenantRepository(session, TENANT_A).add(tenant(TENANT_A, "tenant-a"))
        ResourceRepository(session, TENANT_A).add(resource(TENANT_A, RESOURCE_A, "lente-a"))
        InvestigationRepository(session, TENANT_A).add(investigation())


def test_all_domain_repositories_round_trip(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    _, factory, _ = database
    seed_investigation(factory)
    event = Event(
        tenant_id=TENANT_A,
        event_id=uuid4(),
        source="zabbix",
        source_event_id="event-1",
        resource_id=RESOURCE_A,
        severity=EventSeverity.HIGH,
        state=EventState.OPEN,
        title="CPU alta",
        occurred_at=NOW,
        received_at=NOW + timedelta(seconds=1),
        labels={"trigger": "cpu-high"},
    )
    evidence = Evidence(
        tenant_id=TENANT_A,
        evidence_id=uuid4(),
        investigation_id=INVESTIGATION_A,
        resource_id=RESOURCE_A,
        source="prometheus",
        query_fingerprint="a" * 64,
        interval_start=NOW - timedelta(minutes=15),
        interval_end=NOW,
        retrieved_at=NOW + timedelta(seconds=2),
        result_hash="b" * 64,
        quality=EvidenceQuality.VALID,
        redaction=RedactionLevel.NONE,
        sensitivity=Sensitivity.INTERNAL,
        source_ref="fixture/prometheus/cpu",
        summary="CPU acima de 90%.",
        unit="percent",
    )
    hypothesis = Hypothesis(
        tenant_id=TENANT_A,
        hypothesis_id=uuid4(),
        investigation_id=INVESTIGATION_A,
        claim="Existe saturacao sustentada de CPU.",
        status=HypothesisStatus.SUPPORTED,
        confidence=ConfidenceLevel.PROBABLE,
        supports=(evidence.evidence_id,),
        reasoning_summary="A serie sustenta a hipotese.",
    )

    with tenant_transaction(factory, TENANT_A) as session:
        EventRepository(session, TENANT_A).add(event)
        EvidenceRepository(session, TENANT_A).add(evidence)
        HypothesisRepository(session, TENANT_A).add(hypothesis)

    with tenant_transaction(factory, TENANT_A) as session:
        assert TenantRepository(session, TENANT_A).get(TENANT_A) is not None
        assert ResourceRepository(session, TENANT_A).get(RESOURCE_A) is not None
        assert EventRepository(session, TENANT_A).get(event.event_id) == event
        assert InvestigationRepository(session, TENANT_A).get(INVESTIGATION_A) == investigation()
        assert EvidenceRepository(session, TENANT_A).list_for_investigation(
            INVESTIGATION_A
        ) == [evidence]
        assert HypothesisRepository(session, TENANT_A).list_for_investigation(
            INVESTIGATION_A
        ) == [hypothesis]


def test_repository_guard_and_postgres_rls_block_cross_tenant_access(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    _, factory, _ = database
    with tenant_transaction(factory, TENANT_A) as session:
        TenantRepository(session, TENANT_A).add(tenant(TENANT_A, "tenant-a"))
        ResourceRepository(session, TENANT_A).add(resource(TENANT_A, RESOURCE_A, "lente-a"))
    with tenant_transaction(factory, TENANT_B) as session:
        TenantRepository(session, TENANT_B).add(tenant(TENANT_B, "tenant-b"))
        ResourceRepository(session, TENANT_B).add(resource(TENANT_B, RESOURCE_B, "lente-b"))

    with tenant_transaction(factory, TENANT_A) as session:
        assert ResourceRepository(session, TENANT_A).get(RESOURCE_B) is None
        visible = session.scalars(select(ResourceRow)).all()
        assert [row.resource_id for row in visible] == [RESOURCE_A]
        with pytest.raises(TenantIsolationError):
            ResourceRepository(session, TENANT_A).add(
                resource(TENANT_B, uuid4(), "foreign-resource")
            )

    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_transaction(factory, TENANT_A) as session,
    ):
        session.add(
            ResourceRow(
                resource_id=uuid4(),
                tenant_id=TENANT_B,
                provider="zabbix",
                external_id="host:malicious-cross-tenant",
                name="blocked",
                environment="production",
                owner="SRE",
                criticality="high",
                tags={},
            )
        )
        session.flush()


def test_rls_fails_closed_without_transaction_tenant(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    _, factory, _ = database
    with tenant_transaction(factory, TENANT_A) as session:
        TenantRepository(session, TENANT_A).add(tenant(TENANT_A, "tenant-a"))
        ResourceRepository(session, TENANT_A).add(resource(TENANT_A, RESOURCE_A, "lente-a"))

    with factory() as session, session.begin():
        assert session.scalars(select(ResourceRow)).all() == []
        with pytest.raises(DBAPIError, match="row-level security"):
            session.add(
                ResourceRow(
                    resource_id=uuid4(),
                    tenant_id=TENANT_A,
                    provider="zabbix",
                    external_id="host:no-context",
                    name="blocked-without-context",
                    environment="production",
                    owner="SRE",
                    criticality="high",
                    tags={},
                )
            )
            session.flush()


def test_queue_and_checkpoint_survive_new_engine(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    app_engine, factory, app_url = database
    seed_investigation(factory)

    with tenant_transaction(factory, TENANT_A) as session:
        checkpoints = CheckpointRepository(session, TENANT_A)
        assert checkpoints.latest(INVESTIGATION_A) is None
        with pytest.raises(ValueError, match="cannot be negative"):
            checkpoints.save(INVESTIGATION_A, -1, {})
        checkpoints.save(INVESTIGATION_A, 0, {"state": "received"}, created_at=NOW)
        latest = checkpoints.save(
            INVESTIGATION_A,
            1,
            {"state": "investigating", "evidence_ids": []},
            created_at=NOW + timedelta(seconds=1),
        )
        queue = QueueRepository(session, TENANT_A)
        job_id = queue.enqueue(INVESTIGATION_A, available_at=NOW)
        assert queue.enqueue(INVESTIGATION_A, available_at=NOW) == job_id

    app_engine.dispose()
    restarted_engine = build_engine(app_url)
    restarted_factory = build_session_factory(restarted_engine)

    with tenant_transaction(restarted_factory, TENANT_A) as session:
        assert CheckpointRepository(session, TENANT_A).latest(INVESTIGATION_A) == latest
        queue = QueueRepository(session, TENANT_A)
        lease = queue.lease_next("worker-1", now=NOW + timedelta(seconds=2))
        assert lease is not None
        assert lease.attempts == 1
        assert queue.complete(lease.job_id, "wrong-worker") is False
        assert queue.complete(lease.job_id, "worker-1", now=NOW + timedelta(seconds=3)) is True
        assert queue.lease_next("worker-2", now=NOW + timedelta(seconds=4)) is None

    restarted_engine.dispose()

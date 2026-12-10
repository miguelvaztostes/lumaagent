"""CPU case end to end on PostgreSQL: RLS-scoped store, compare-and-set states, checkpoints."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from luma.audit import InMemoryAuditSink
from luma.connectors import MetricFixture, MockConnector
from luma.domain import (
    ConfidenceLevel,
    Criticality,
    Environment,
    HypothesisStatus,
    Investigation,
    InvestigationBudget,
    InvestigationState,
    Resource,
    Tenant,
)
from luma.evidence import EvidenceEngine
from luma.investigation import InvestigationInput, Investigator, PostgresInvestigationStore
from luma.models import FakeModelClient, GuardedModelClient, InMemoryTraceSink, ModelRequest
from luma.persistence import (
    EvidenceRepository,
    HypothesisRepository,
    InvestigationRepository,
    ResourceRepository,
    TenantRepository,
    tenant_transaction,
)
from luma.policies import ToolPolicy
from luma.tools import ConnectorRegistry, ToolBroker

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TENANT_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


def seed(factory: sessionmaker[Session], tenant_id: UUID) -> tuple[Resource, Investigation]:
    resource = Resource(
        tenant_id=tenant_id,
        resource_id=uuid4(),
        provider="zabbix",
        external_id="web-01",
        name="web-01",
        environment=Environment.PRODUCTION,
        criticality=Criticality.HIGH,
    )
    investigation = Investigation(
        tenant_id=tenant_id,
        investigation_id=uuid4(),
        resource_id=resource.resource_id,
        state=InvestigationState.RECEIVED,
        policy_snapshot="p1",
        deadline=NOW + timedelta(minutes=3),
        budget=InvestigationBudget(),
        created_at=NOW,
        updated_at=NOW,
    )
    with tenant_transaction(factory, tenant_id) as session:
        TenantRepository(session, tenant_id).add(
            Tenant(
                tenant_id=tenant_id,
                slug=f"t-{tenant_id.hex[:6]}",
                name="t",
                policy_version=1,
                created_at=NOW,
            )
        )
        ResourceRepository(session, tenant_id).add(resource)
        InvestigationRepository(session, tenant_id).add(investigation)
    return resource, investigation


class Resolver:
    def __init__(self, *resources: Resource) -> None:
        self._by_id = {r.resource_id: r for r in resources}

    def resolve(self, tenant_id: UUID, resource_id: UUID) -> Resource | None:
        found = self._by_id.get(resource_id)
        return found if found and found.tenant_id == tenant_id else None


class Policies:
    def policy_for(self, tenant_id: UUID) -> ToolPolicy | None:
        return ToolPolicy(
            tenant_id=tenant_id,
            version=1,
            allowed_tools=frozenset({"query_metric", "list_alerts", "describe_resource"}),
            allowed_providers=frozenset({"zabbix"}),
            allowed_environments=frozenset({Environment.PRODUCTION}),
            max_window=timedelta(hours=1),
        )


def investigator(
    factory: sessionmaker[Session], script: list[Any], *resources: Resource
) -> Investigator:
    connector = MockConnector(
        mock_provider="zabbix",
        metrics={
            ("web-01", "cpu.util"): MetricFixture("percent", tuple(95.0 for _ in range(60))),
            ("web-01", "cpu.load"): MetricFixture("load", tuple(12.0 for _ in range(60))),
        },
        resources={"web-01": {"os": "linux"}},
        clock=lambda: NOW,
    )
    registry = ConnectorRegistry()
    for resource in resources:
        registry.register(resource.tenant_id, connector)
    resolver = Resolver(*resources)
    return Investigator(
        model=GuardedModelClient(
            FakeModelClient(script), traces=InMemoryTraceSink(), backoff_seconds=0
        ),
        broker=ToolBroker(registry, resolver, Policies(), InMemoryAuditSink(), clock=lambda: NOW),
        resources=resolver,
        engine=EvidenceEngine(clock=lambda: NOW),
        store=PostgresInvestigationStore(factory),
        clock=lambda: NOW,
    )


def ids_where(request: ModelRequest, needle: str) -> list[str]:
    return [
        block.source.removeprefix("evidence:")
        for message in request.messages
        for block in message.untrusted
        if block.source.startswith("evidence:") and needle in json.loads(block.content)["summary"]
    ]


def plan(resource_id: UUID) -> dict[str, Any]:
    return {
        "hypotheses": [
            {
                "claim": "Saturacao de CPU",
                "kind": "cause",
                "query": {
                    "tool": "query_metric",
                    "resource_id": str(resource_id),
                    "arguments_json": '{"metric": "cpu.load"}',
                },
            }
        ]
    }


def supported(request: ModelRequest) -> dict[str, Any]:
    refs = ids_where(request, "cpu.util") + ids_where(request, "cpu.load")
    return {
        "assessments": [
            {
                "index": 0,
                "status": "supported",
                "supports": refs,
                "refutes": [],
                "missing": [],
                "summary": "CPU e load altos na mesma janela",
            }
        ],
        "next_queries": [],
        "finished": True,
    }


def test_cpu_case_persists_state_evidence_hypotheses_and_checkpoints(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    _, factory, _ = database
    resource, inv = seed(factory, TENANT_A)
    seed(factory, TENANT_B)

    report = investigator(factory, [plan(resource.resource_id), supported], resource).run(
        InvestigationInput(investigation=inv, resource=resource, primary_metric="cpu.util")
    )

    assert report.state is InvestigationState.COMPLETED
    with tenant_transaction(factory, TENANT_A) as session:
        stored = InvestigationRepository(session, TENANT_A).get(inv.investigation_id)
        hypotheses = HypothesisRepository(session, TENANT_A).list_for_investigation(
            inv.investigation_id
        )
        evidence = EvidenceRepository(session, TENANT_A).list_for_investigation(
            inv.investigation_id
        )
    assert stored is not None and stored.state is InvestigationState.COMPLETED
    assert stored.model_version == "fake-model@v1"
    (hypothesis,) = hypotheses
    assert hypothesis.status is HypothesisStatus.SUPPORTED
    assert hypothesis.confidence is ConfidenceLevel.PROBABLE
    assert set(hypothesis.supports) <= {e.evidence_id for e in evidence}

    store = PostgresInvestigationStore(factory)
    checkpoint = store.latest_checkpoint(TENANT_A, inv.investigation_id)
    assert checkpoint is not None and checkpoint[1]["phase"] == "completed"
    # Tenant B sees nothing of tenant A's investigation.
    assert store.state_of(TENANT_B, inv.investigation_id) is None
    assert store.latest_checkpoint(TENANT_B, inv.investigation_id) is None
    assert store.evidence(TENANT_B, inv.investigation_id, report.evidence_ids) == []


def test_api_cancellation_wins_over_running_worker(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    _, factory, _ = database
    resource, inv = seed(factory, TENANT_A)
    store = PostgresInvestigationStore(factory)

    def cancel(request: ModelRequest) -> dict[str, Any]:
        assert store.request_cancel(TENANT_A, request.investigation_id, NOW)
        return plan(resource.resource_id)

    report = investigator(factory, [cancel], resource).run(
        InvestigationInput(investigation=inv, resource=resource, primary_metric="cpu.util")
    )
    assert report.state is InvestigationState.CANCELLED
    assert store.state_of(TENANT_A, inv.investigation_id) is InvestigationState.CANCELLED
    assert not store.transition(TENANT_A, inv.investigation_id, InvestigationState.COMPLETED, NOW)
    assert not store.request_cancel(TENANT_B, inv.investigation_id, NOW)

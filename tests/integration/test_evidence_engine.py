from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from luma.connectors import Capability, ConnectorResult, DataPoint, ResultStatus
from luma.domain import (
    Criticality,
    Environment,
    Investigation,
    InvestigationBudget,
    InvestigationState,
    Resource,
    Tenant,
)
from luma.evidence import EvidenceEngine
from luma.persistence import (
    EvidenceRepository,
    InvestigationRepository,
    ResourceRepository,
    TenantRepository,
    tenant_transaction,
)

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TENANT_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


def seed(factory: sessionmaker[Session], tenant_id: UUID) -> tuple[Resource, UUID]:
    resource = Resource(
        tenant_id=tenant_id,
        resource_id=uuid4(),
        provider="zabbix",
        external_id="web-01",
        name="web-01",
        environment=Environment.PRODUCTION,
        criticality=Criticality.HIGH,
    )
    investigation_id = uuid4()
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
        InvestigationRepository(session, tenant_id).add(
            Investigation(
                tenant_id=tenant_id,
                investigation_id=investigation_id,
                resource_id=resource.resource_id,
                state=InvestigationState.INVESTIGATING,
                policy_snapshot="p1",
                deadline=NOW + timedelta(minutes=3),
                budget=InvestigationBudget(max_cost_usd=Decimal("1")),
                created_at=NOW,
                updated_at=NOW,
            )
        )
    return resource, investigation_id


def test_evidence_with_statistics_round_trips_and_stays_in_tenant(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    _, factory, _ = database
    resource_a, investigation_a = seed(factory, TENANT_A)
    resource_b, investigation_b = seed(factory, TENANT_B)
    engine = EvidenceEngine(factory, clock=lambda: NOW)
    window = (NOW - timedelta(minutes=2), NOW)
    result = ConnectorResult(
        status=ResultStatus.OK,
        capability=Capability.QUERY_METRIC,
        provider="zabbix",
        source_ref="zabbix:host/web-01/cpu.util",
        retrieved_at=NOW,
        unit="%",
        points=(
            DataPoint(at=window[0], value=0.0),
            DataPoint(at=window[0] + timedelta(minutes=1), value=None),
        ),
    )

    evidence_a = engine.record(
        engine.build(
            tenant_id=TENANT_A,
            investigation_id=investigation_a,
            resource=resource_a,
            tool="query_metric",
            tool_version=1,
            arguments={"metric": "cpu.util"},
            result=result,
            window=window,
        )
    )
    evidence_b = engine.record(
        engine.build(
            tenant_id=TENANT_B,
            investigation_id=investigation_b,
            resource=resource_b,
            tool="query_metric",
            tool_version=1,
            arguments={"metric": "cpu.util"},
            result=result,
            window=window,
        )
    )

    with tenant_transaction(factory, TENANT_A) as session:
        repository = EvidenceRepository(session, TENANT_A)
        [stored] = repository.list_for_investigation(investigation_a)
        assert stored == evidence_a
        assert stored.statistics is not None
        assert (stored.statistics.minimum, stored.statistics.missing) == (0.0, 1)
        found = repository.get_many([evidence_a.evidence_id, evidence_b.evidence_id, uuid4()])
        assert [item.evidence_id for item in found] == [evidence_a.evidence_id]
        assert repository.get_many([]) == []

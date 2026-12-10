"""Topology and change sources: bounded graph, temporal validity, inferred opt-in, tenant limits."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from luma.domain import Criticality, Environment, Resource, Tenant
from luma.knowledge import (
    ChangeAdapterError,
    ChangeEvent,
    ChangeKind,
    DependencyKind,
    Direction,
    Origin,
    TopologyService,
    deployment_to_change,
)
from luma.persistence import ResourceRepository, TenantRepository, tenant_transaction

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TENANT_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


def seed(factory: sessionmaker[Session], tenant_id: UUID, *names: str) -> dict[str, Resource]:
    created: dict[str, Resource] = {}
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
        for name in names:
            resource = Resource(
                tenant_id=tenant_id,
                resource_id=uuid4(),
                provider="zabbix",
                external_id=name,
                name=name,
                environment=Environment.PRODUCTION,
                criticality=Criticality.HIGH,
            )
            ResourceRepository(session, tenant_id).add(resource)
            created[name] = resource
    return created


@pytest.fixture
def topo(database: tuple[Engine, sessionmaker[Session], str]) -> TopologyService:
    _, factory, _ = database
    return TopologyService(factory, clock=lambda: NOW)


def test_graph_follows_dependencies_with_depth_direction_and_resources(
    database: tuple[Engine, sessionmaker[Session], str], topo: TopologyService
) -> None:
    _, factory, _ = database
    hosts = seed(factory, TENANT_A, "web-01", "db-01", "mq-01")
    web = topo.add_service(TENANT_A, "checkout", Criticality.CRITICAL, owner="time-pagamentos")
    api = topo.add_service(TENANT_A, "payments-api", Criticality.HIGH)
    db = topo.add_service(TENANT_A, "payments-db", Criticality.CRITICAL)
    mq = topo.add_service(TENANT_A, "events-mq", Criticality.MEDIUM)
    since = NOW - timedelta(days=1)
    topo.link_resource(TENANT_A, web.service_id, hosts["web-01"].resource_id, valid_from=since)
    topo.link_resource(TENANT_A, db.service_id, hosts["db-01"].resource_id, valid_from=since)
    topo.link_resource(
        TENANT_A,
        mq.service_id,
        hosts["mq-01"].resource_id,
        origin=Origin.INFERRED,
        valid_from=since,
    )
    topo.add_dependency(
        TENANT_A, web.service_id, api.service_id, DependencyKind.CALLS, valid_from=since
    )
    topo.add_dependency(
        TENANT_A, api.service_id, db.service_id, DependencyKind.WRITES, valid_from=since
    )
    topo.add_dependency(
        TENANT_A,
        api.service_id,
        mq.service_id,
        DependencyKind.QUEUES,
        origin=Origin.INFERRED,
        valid_from=since,
    )

    assert [s.name for s in topo.services_for_resource(TENANT_A, hosts["db-01"].resource_id)] == [
        "payments-db"
    ]

    one = topo.neighborhood(TENANT_A, web.service_id, direction=Direction.DOWNSTREAM)
    assert {s.name for s in one.services} == {"checkout", "payments-api"}

    two = topo.neighborhood(TENANT_A, web.service_id, direction=Direction.DOWNSTREAM, depth=2)
    assert {s.name for s in two.services} == {"checkout", "payments-api", "payments-db"}
    assert two.resources[db.service_id] == (hosts["db-01"].resource_id,)

    inferred = topo.neighborhood(
        TENANT_A, web.service_id, direction=Direction.DOWNSTREAM, depth=2, include_inferred=True
    )
    assert "events-mq" in {s.name for s in inferred.services}
    assert any(e.origin is Origin.INFERRED for e in inferred.edges)

    impact = topo.neighborhood(TENANT_A, db.service_id, direction=Direction.UPSTREAM, depth=3)
    assert {s.name for s in impact.services} == {"payments-db", "payments-api", "checkout"}

    capped = topo.neighborhood(TENANT_A, web.service_id, depth=3, max_nodes=2)
    assert capped.truncated and len(capped.services) == 2

    # Temporal validity: a retired dependency disappears from "now" but not from the past.
    assert topo.retire_dependency(TENANT_A, api.service_id, db.service_id, NOW) == 1
    now_view = topo.neighborhood(TENANT_A, api.service_id, direction=Direction.DOWNSTREAM)
    past_view = topo.neighborhood(
        TENANT_A, api.service_id, direction=Direction.DOWNSTREAM, at=NOW - timedelta(hours=1)
    )
    assert "payments-db" not in {s.name for s in now_view.services}
    assert "payments-db" in {s.name for s in past_view.services}


def test_graph_is_limited_to_the_tenant(
    database: tuple[Engine, sessionmaker[Session], str], topo: TopologyService
) -> None:
    _, factory, _ = database
    hosts_a = seed(factory, TENANT_A, "web-01")
    hosts_b = seed(factory, TENANT_B, "web-01")
    a = topo.add_service(TENANT_A, "checkout", Criticality.HIGH)
    b = topo.add_service(TENANT_B, "checkout", Criticality.HIGH)
    topo.link_resource(TENANT_A, a.service_id, hosts_a["web-01"].resource_id)

    # Cross-tenant edges and links are impossible (composite FKs under RLS).
    with pytest.raises((IntegrityError, DBAPIError)):
        topo.add_dependency(TENANT_A, a.service_id, b.service_id, DependencyKind.CALLS)
    with pytest.raises((IntegrityError, DBAPIError)):
        topo.link_resource(TENANT_A, a.service_id, hosts_b["web-01"].resource_id)
    with pytest.raises((IntegrityError, DBAPIError)):
        topo.add_dependency(TENANT_B, a.service_id, b.service_id, DependencyKind.CALLS)

    # Tenant B cannot expand or read tenant A's graph, even by guessing IDs.
    graph = topo.neighborhood(TENANT_B, a.service_id, depth=3)
    assert graph.services == () and graph.edges == ()
    assert topo.services_for_resource(TENANT_B, hosts_a["web-01"].resource_id) == []
    assert [
        s.name for s in topo.services_for_resource(TENANT_A, hosts_a["web-01"].resource_id)
    ] == ["checkout"]


def test_changes_are_idempotent_scoped_and_windowed(
    database: tuple[Engine, sessionmaker[Session], str], topo: TopologyService
) -> None:
    _, factory, _ = database
    seed(factory, TENANT_A)
    seed(factory, TENANT_B)
    api = topo.add_service(TENANT_A, "payments-api", Criticality.HIGH)
    other = topo.add_service(TENANT_B, "payments-api", Criticality.HIGH)
    payload = {
        "id": "deploy-981",
        "service": "payments-api",
        "version": "2.14.0",
        "environment": "production",
        "author": "ci-bot",
        "finished_at": (NOW - timedelta(minutes=20)).isoformat(),
    }
    change = deployment_to_change(TENANT_A, payload, {"payments-api": api.service_id}, now=NOW)
    assert change.kind is ChangeKind.DEPLOY and change.service_id == api.service_id
    assert topo.record_change(change)
    assert not topo.record_change(change.model_copy(update={"change_id": uuid4()}))

    start, end = NOW - timedelta(hours=1), NOW
    found = topo.changes_near(TENANT_A, service_ids=[api.service_id], start=start, end=end)
    assert [c.source_change_id for c in found] == ["deploy-981"]
    assert topo.changes_near(TENANT_B, service_ids=[api.service_id], start=start, end=end) == []
    assert topo.changes_near(TENANT_B, service_ids=[other.service_id], start=start, end=end) == []
    assert (
        topo.changes_near(
            TENANT_A, service_ids=[api.service_id], start=NOW - timedelta(minutes=5), end=NOW
        )
        == []
    )
    assert topo.changes_near(TENANT_A, start=start, end=end) == []

    foreign = ChangeEvent(
        tenant_id=TENANT_A,
        change_id=uuid4(),
        source="deploy",
        source_change_id="x-1",
        service_id=other.service_id,
        kind=ChangeKind.DEPLOY,
        title="tentativa cruzada",
        occurred_at=NOW,
        recorded_at=NOW,
    )
    with pytest.raises((IntegrityError, DBAPIError)):
        topo.record_change(foreign)


def test_change_adapter_rejects_unknown_services_and_bad_payloads() -> None:
    known = {"payments-api": uuid4()}
    base = {
        "id": "d-1",
        "service": "payments-api",
        "version": "1",
        "environment": "production",
        "finished_at": NOW.isoformat(),
    }
    with pytest.raises(ChangeAdapterError):
        deployment_to_change(TENANT_A, base | {"service": "nova"}, known, now=NOW)
    with pytest.raises(ChangeAdapterError):
        deployment_to_change(TENANT_A, base | {"tenant_id": str(TENANT_B)}, known, now=NOW)
    with pytest.raises(ChangeAdapterError):
        deployment_to_change(TENANT_A, base | {"finished_at": "ontem"}, known, now=NOW)
    redacted = deployment_to_change(
        TENANT_A, base | {"version": "1 token=abcdef0123456789abcdef"}, known, now=NOW
    )
    assert "abcdef0123456789abcdef" not in redacted.title

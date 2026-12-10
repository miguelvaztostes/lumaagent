from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from luma.domain import Criticality, Environment, Resource, Tenant
from luma.persistence import ResourceRepository, TenantRepository, tenant_transaction
from luma.tools.resolvers import RepositoryResourceResolver

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TENANT_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


def seed(factory: sessionmaker[Session], tenant_id: UUID, slug: str) -> UUID:
    resource_id = uuid4()
    with tenant_transaction(factory, tenant_id) as session:
        TenantRepository(session, tenant_id).add(
            Tenant(tenant_id=tenant_id, slug=slug, name=slug, policy_version=1, created_at=NOW)
        )
        ResourceRepository(session, tenant_id).add(
            Resource(
                tenant_id=tenant_id,
                resource_id=resource_id,
                provider="zabbix",
                external_id="web-01",
                name="web-01",
                environment=Environment.PRODUCTION,
                criticality=Criticality.HIGH,
            )
        )
    return resource_id


def test_resolver_cannot_cross_tenants(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    _, factory, _ = database
    resource_a = seed(factory, TENANT_A, "tenant-a")
    resource_b = seed(factory, TENANT_B, "tenant-b")
    resolver = RepositoryResourceResolver(factory)

    found = resolver.resolve(TENANT_A, resource_a)
    assert found is not None and found.tenant_id == TENANT_A
    assert resolver.resolve(TENANT_A, resource_b) is None
    assert resolver.resolve(TENANT_A, uuid4()) is None

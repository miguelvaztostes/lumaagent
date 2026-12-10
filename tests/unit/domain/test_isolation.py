from datetime import UTC, datetime
from uuid import UUID

import pytest

from luma.domain import Tenant, TenantIsolationError, TenantStatus, ensure_tenant_scope

TENANT_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


def make_tenant(tenant_id: UUID, slug: str) -> Tenant:
    return Tenant(
        tenant_id=tenant_id,
        slug=slug,
        name=slug,
        policy_version=1,
        status=TenantStatus.ACTIVE,
        created_at=datetime(2026, 12, 10, tzinfo=UTC),
    )


def test_same_tenant_records_are_accepted() -> None:
    tenant = make_tenant(TENANT_A, "tenant-a")

    ensure_tenant_scope(TENANT_A, tenant)


def test_cross_tenant_record_fails_closed() -> None:
    foreign_tenant = make_tenant(TENANT_B, "tenant-b")

    with pytest.raises(TenantIsolationError, match="authenticated tenant"):
        ensure_tenant_scope(TENANT_A, foreign_tenant)


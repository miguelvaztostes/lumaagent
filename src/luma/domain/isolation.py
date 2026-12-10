"""Explicit cross-tenant association guard."""

from typing import Protocol
from uuid import UUID


class TenantScoped(Protocol):
    tenant_id: UUID


class TenantIsolationError(ValueError):
    """Raised before records from different tenants can be associated."""


def ensure_tenant_scope(expected_tenant_id: UUID, *records: TenantScoped) -> None:
    """Fail closed if any record is outside the authenticated tenant."""
    for record in records:
        if record.tenant_id != expected_tenant_id:
            raise TenantIsolationError("record does not belong to the authenticated tenant")


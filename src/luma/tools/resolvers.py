"""PostgreSQL-backed resource resolution, scoped by RLS to the caller's tenant."""

from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from luma.domain import Resource
from luma.persistence import ResourceRepository, tenant_transaction


class RepositoryResourceResolver:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def resolve(self, tenant_id: UUID, resource_id: UUID) -> Resource | None:
        with tenant_transaction(self._factory, tenant_id) as session:
            return ResourceRepository(session, tenant_id).get(resource_id)

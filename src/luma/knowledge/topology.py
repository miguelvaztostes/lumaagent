"""Service catalog, resource-service relations, dependencies and change events.

Every query runs in a tenant-scoped transaction (RLS) with an explicit tenant predicate, and every
relation is a composite foreign key on (tenant_id, id), so the graph cannot cross tenants. Graph
expansion only *suggests* resources to look at: any query on them still goes through the Tool
Broker and its policy. Relations carry their origin (declared, imported, observed, inferred) and
validity interval; inferred relations are opt-in.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID, uuid4

from pydantic import Field, ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from luma.domain import Criticality
from luma.domain.base import AwareDateTime, DomainModel, TenantScopedModel
from luma.evidence.redaction import redact
from luma.persistence.database import tenant_transaction
from luma.persistence.models import (
    ChangeEventRow,
    TopologyDependencyRow,
    TopologyLinkRow,
    TopologyServiceRow,
)

MAX_DEPTH = 3
MAX_NODES = 50
MAX_CHANGES = 100


class Origin(StrEnum):
    DECLARED = "declared"
    IMPORTED = "imported"
    OBSERVED = "observed"
    INFERRED = "inferred"


class DependencyKind(StrEnum):
    CALLS = "calls"
    READS = "reads"
    WRITES = "writes"
    QUEUES = "queues"
    RUNS_ON = "runs_on"


class Direction(StrEnum):
    DOWNSTREAM = "downstream"  # what this service depends on
    UPSTREAM = "upstream"  # who depends on this service (impact)
    BOTH = "both"


class ChangeKind(StrEnum):
    DEPLOY = "deploy"
    CONFIG = "config"
    INFRA = "infra"
    FEATURE_FLAG = "feature_flag"
    MAINTENANCE = "maintenance"


class Service(TenantScopedModel):
    service_id: UUID
    name: Annotated[str, Field(min_length=1, max_length=160)]
    owner: Annotated[str, Field(max_length=160)] | None = None
    criticality: Criticality
    created_at: AwareDateTime


class Dependency(DomainModel):
    from_service_id: UUID
    to_service_id: UUID
    kind: DependencyKind
    origin: Origin


class ChangeEvent(TenantScopedModel):
    change_id: UUID
    source: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{1,31}$")]
    source_change_id: Annotated[str, Field(min_length=1, max_length=256)]
    service_id: UUID | None = None
    resource_id: UUID | None = None
    kind: ChangeKind
    title: Annotated[str, Field(min_length=1, max_length=512)]
    author: Annotated[str, Field(max_length=160)] | None = None
    occurred_at: AwareDateTime
    recorded_at: AwareDateTime


@dataclass(frozen=True)
class Graph:
    root: UUID
    services: tuple[Service, ...]
    edges: tuple[Dependency, ...]
    resources: Mapping[UUID, tuple[UUID, ...]] = field(default_factory=dict)
    truncated: bool = False


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _active(valid_from: Any, valid_to: Any, at: datetime) -> Any:
    return and_(valid_from <= at, or_(valid_to.is_(None), valid_to > at))


def _service(row: TopologyServiceRow) -> Service:
    return Service(
        tenant_id=row.tenant_id,
        service_id=row.service_id,
        name=row.name,
        owner=row.owner,
        criticality=Criticality(row.criticality),
        created_at=row.created_at,
    )


def _change(row: ChangeEventRow) -> ChangeEvent:
    return ChangeEvent(
        tenant_id=row.tenant_id,
        change_id=row.change_id,
        source=row.source,
        source_change_id=row.source_change_id,
        service_id=row.service_id,
        resource_id=row.resource_id,
        kind=ChangeKind(row.kind),
        title=row.title,
        author=row.author,
        occurred_at=row.occurred_at,
        recorded_at=row.recorded_at,
    )


class TopologyService:
    def __init__(
        self, factory: sessionmaker[Session], *, clock: Callable[[], datetime] = _utc_now
    ) -> None:
        self._factory = factory
        self._clock = clock

    # ------------------------------------------------------------------ catalog

    def add_service(
        self,
        tenant_id: UUID,
        name: str,
        criticality: Criticality,
        owner: str | None = None,
    ) -> Service:
        service = Service(
            tenant_id=tenant_id,
            service_id=uuid4(),
            name=name,
            owner=owner,
            criticality=criticality,
            created_at=self._clock(),
        )
        with tenant_transaction(self._factory, tenant_id) as session:
            session.add(
                TopologyServiceRow(
                    service_id=service.service_id,
                    tenant_id=tenant_id,
                    name=service.name,
                    owner=service.owner,
                    criticality=service.criticality.value,
                    created_at=service.created_at,
                )
            )
        return service

    def link_resource(
        self,
        tenant_id: UUID,
        service_id: UUID,
        resource_id: UUID,
        *,
        origin: Origin = Origin.DECLARED,
        valid_from: datetime | None = None,
    ) -> None:
        with tenant_transaction(self._factory, tenant_id) as session:
            session.add(
                TopologyLinkRow(
                    tenant_id=tenant_id,
                    service_id=service_id,
                    resource_id=resource_id,
                    origin=origin.value,
                    valid_from=valid_from or self._clock(),
                    valid_to=None,
                )
            )

    def add_dependency(
        self,
        tenant_id: UUID,
        from_service_id: UUID,
        to_service_id: UUID,
        kind: DependencyKind,
        *,
        origin: Origin = Origin.DECLARED,
        valid_from: datetime | None = None,
    ) -> None:
        with tenant_transaction(self._factory, tenant_id) as session:
            session.add(
                TopologyDependencyRow(
                    dependency_id=uuid4(),
                    tenant_id=tenant_id,
                    from_service_id=from_service_id,
                    to_service_id=to_service_id,
                    kind=kind.value,
                    origin=origin.value,
                    valid_from=valid_from or self._clock(),
                    valid_to=None,
                )
            )

    def retire_dependency(
        self, tenant_id: UUID, from_service_id: UUID, to_service_id: UUID, at: datetime
    ) -> int:
        with tenant_transaction(self._factory, tenant_id) as session:
            rows = session.scalars(
                select(TopologyDependencyRow).where(
                    TopologyDependencyRow.tenant_id == tenant_id,
                    TopologyDependencyRow.from_service_id == from_service_id,
                    TopologyDependencyRow.to_service_id == to_service_id,
                    TopologyDependencyRow.valid_to.is_(None),
                )
            ).all()
            for row in rows:
                row.valid_to = at
            return len(rows)

    # ------------------------------------------------------------------ queries

    def services_for_resource(
        self, tenant_id: UUID, resource_id: UUID, *, at: datetime | None = None
    ) -> list[Service]:
        moment = at or self._clock()
        with tenant_transaction(self._factory, tenant_id) as session:
            rows = session.scalars(
                select(TopologyServiceRow)
                .join(
                    TopologyLinkRow,
                    and_(
                        TopologyLinkRow.tenant_id == TopologyServiceRow.tenant_id,
                        TopologyLinkRow.service_id == TopologyServiceRow.service_id,
                    ),
                )
                .where(
                    TopologyServiceRow.tenant_id == tenant_id,
                    TopologyLinkRow.resource_id == resource_id,
                    _active(TopologyLinkRow.valid_from, TopologyLinkRow.valid_to, moment),
                )
                .order_by(TopologyServiceRow.name)
            ).all()
            return [_service(row) for row in rows]

    def neighborhood(
        self,
        tenant_id: UUID,
        service_id: UUID,
        *,
        direction: Direction = Direction.BOTH,
        depth: int = 1,
        include_inferred: bool = False,
        at: datetime | None = None,
        max_nodes: int = MAX_NODES,
    ) -> Graph:
        """Bounded breadth-first expansion inside one tenant."""
        depth = max(0, min(depth, MAX_DEPTH))
        max_nodes = max(1, min(max_nodes, MAX_NODES))
        moment = at or self._clock()
        origins = [o.value for o in Origin if include_inferred or o is not Origin.INFERRED]
        with tenant_transaction(self._factory, tenant_id) as session:
            root = session.scalar(
                select(TopologyServiceRow).where(
                    TopologyServiceRow.tenant_id == tenant_id,
                    TopologyServiceRow.service_id == service_id,
                )
            )
            if root is None:
                return Graph(root=service_id, services=(), edges=())
            seen: dict[UUID, TopologyServiceRow] = {root.service_id: root}
            edges: dict[tuple[UUID, UUID, str], Dependency] = {}
            frontier = {root.service_id}
            truncated = False
            for _ in range(depth):
                if not frontier:
                    break
                conditions = []
                if direction in {Direction.DOWNSTREAM, Direction.BOTH}:
                    conditions.append(TopologyDependencyRow.from_service_id.in_(frontier))
                if direction in {Direction.UPSTREAM, Direction.BOTH}:
                    conditions.append(TopologyDependencyRow.to_service_id.in_(frontier))
                rows = session.scalars(
                    select(TopologyDependencyRow).where(
                        TopologyDependencyRow.tenant_id == tenant_id,
                        TopologyDependencyRow.origin.in_(origins),
                        _active(
                            TopologyDependencyRow.valid_from,
                            TopologyDependencyRow.valid_to,
                            moment,
                        ),
                        or_(*conditions),
                    )
                ).all()
                next_ids: set[UUID] = set()
                for row in rows:
                    for other in (row.from_service_id, row.to_service_id):
                        if other not in seen and other not in next_ids:
                            if len(seen) + len(next_ids) >= max_nodes:
                                truncated = True
                                continue
                            next_ids.add(other)
                    known = set(seen) | next_ids
                    if row.from_service_id in known and row.to_service_id in known:
                        edges[(row.from_service_id, row.to_service_id, row.kind)] = Dependency(
                            from_service_id=row.from_service_id,
                            to_service_id=row.to_service_id,
                            kind=DependencyKind(row.kind),
                            origin=Origin(row.origin),
                        )
                if next_ids:
                    for service_row in session.scalars(
                        select(TopologyServiceRow).where(
                            TopologyServiceRow.tenant_id == tenant_id,
                            TopologyServiceRow.service_id.in_(next_ids),
                        )
                    ):
                        seen[service_row.service_id] = service_row
                frontier = next_ids

            links = session.scalars(
                select(TopologyLinkRow).where(
                    TopologyLinkRow.tenant_id == tenant_id,
                    TopologyLinkRow.service_id.in_(list(seen)),
                    TopologyLinkRow.origin.in_(origins),
                    _active(TopologyLinkRow.valid_from, TopologyLinkRow.valid_to, moment),
                )
            ).all()
            resources: dict[UUID, list[UUID]] = {}
            for link in links:
                resources.setdefault(link.service_id, []).append(link.resource_id)
            return Graph(
                root=service_id,
                services=tuple(sorted((_service(r) for r in seen.values()), key=lambda s: s.name)),
                edges=tuple(edges.values()),
                resources={k: tuple(sorted(v, key=str)) for k, v in resources.items()},
                truncated=truncated,
            )

    # ------------------------------------------------------------------ changes

    def record_change(self, change: ChangeEvent) -> bool:
        """Idempotent by (tenant, source, source_change_id). Returns True when new."""
        with tenant_transaction(self._factory, change.tenant_id) as session:
            result = session.execute(
                insert(ChangeEventRow)
                .values(
                    change_id=change.change_id,
                    tenant_id=change.tenant_id,
                    source=change.source,
                    source_change_id=change.source_change_id,
                    service_id=change.service_id,
                    resource_id=change.resource_id,
                    kind=change.kind.value,
                    title=change.title,
                    author=change.author,
                    occurred_at=change.occurred_at,
                    recorded_at=change.recorded_at,
                )
                .on_conflict_do_nothing(constraint="uq_change_events_source")
                .returning(ChangeEventRow.change_id)
            )
            return result.scalar_one_or_none() is not None

    def changes_near(
        self,
        tenant_id: UUID,
        *,
        start: datetime,
        end: datetime,
        service_ids: Iterable[UUID] = (),
        resource_ids: Iterable[UUID] = (),
        limit: int = MAX_CHANGES,
    ) -> list[ChangeEvent]:
        services, resources = list(service_ids), list(resource_ids)
        if end < start or not (services or resources):
            return []
        scope = []
        if services:
            scope.append(ChangeEventRow.service_id.in_(services))
        if resources:
            scope.append(ChangeEventRow.resource_id.in_(resources))
        with tenant_transaction(self._factory, tenant_id) as session:
            rows = session.scalars(
                select(ChangeEventRow)
                .where(
                    ChangeEventRow.tenant_id == tenant_id,
                    ChangeEventRow.occurred_at >= start,
                    ChangeEventRow.occurred_at <= end,
                    or_(*scope),
                )
                .order_by(ChangeEventRow.occurred_at.desc())
                .limit(max(1, min(limit, MAX_CHANGES)))
            ).all()
            return [_change(row) for row in rows]


class DeploymentNotice(DomainModel):
    """Generic CI/CD deployment payload accepted by the change adapter (closed schema)."""

    id: Annotated[str, Field(min_length=1, max_length=256)]
    service: Annotated[str, Field(min_length=1, max_length=160)]
    version: Annotated[str, Field(min_length=1, max_length=128)]
    environment: Annotated[str, Field(min_length=1, max_length=32)]
    author: Annotated[str, Field(max_length=160)] | None = None
    finished_at: AwareDateTime


class ChangeAdapterError(ValueError):
    pass


def deployment_to_change(
    tenant_id: UUID,
    payload: Mapping[str, Any],
    services_by_name: Mapping[str, UUID],
    *,
    source: str = "deploy",
    now: datetime,
) -> ChangeEvent:
    """Normalize a deployment notice. The service must already exist in this tenant's catalog;
    unknown names are rejected instead of creating catalog entries from untrusted input."""
    try:
        notice = DeploymentNotice.model_validate(payload, strict=False)
    except ValidationError:
        raise ChangeAdapterError("invalid deployment notice") from None
    service_id = services_by_name.get(notice.service)
    if service_id is None:
        raise ChangeAdapterError("unknown service for this tenant")
    title = redact(f"deploy {notice.service} {notice.version} em {notice.environment}").text
    return ChangeEvent(
        tenant_id=tenant_id,
        change_id=uuid4(),
        source=source,
        source_change_id=notice.id,
        service_id=service_id,
        kind=ChangeKind.DEPLOY,
        title=title[:512],
        author=notice.author,
        occurred_at=notice.finished_at,
        recorded_at=now,
    )

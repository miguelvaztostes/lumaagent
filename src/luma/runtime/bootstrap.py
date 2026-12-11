"""Idempotent lab/pilot bootstrap: tenant, resources, webhook integration and workspace grant.

Run as ``python -m luma.runtime.bootstrap``. Reads ``LUMA_DATABASE_URL``, ``LUMA_RUNTIME_CONFIG``
and ``LUMA_BOOTSTRAP_FILE`` (JSON describing the tenant). The workspace token is read from
``LUMA_WORKSPACE_TOKEN`` and only its SHA-256 is written to ``LUMA_API_TOKENS_FILE``. Nothing
secret is printed.
"""

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

from pydantic import Field
from sqlalchemy.orm import Session, sessionmaker

from luma.api.auth import grant_for
from luma.domain import (
    Criticality,
    Environment,
    IngestionSource,
    Integration,
    Resource,
    Tenant,
)
from luma.domain.base import DomainModel
from luma.persistence import (
    IntegrationRepository,
    ResourceRepository,
    TenantRepository,
    tenant_transaction,
)
from luma.workspace import Role


class ResourceSeed(DomainModel):
    resource_id: UUID
    provider: Annotated[str, Field(pattern=r"^(zabbix|prometheus|loki|postgres|ssh)$")]
    external_id: Annotated[str, Field(min_length=1, max_length=256)]
    name: Annotated[str, Field(min_length=1, max_length=120)]
    environment: Environment = Environment.TEST
    criticality: Criticality = Criticality.HIGH


class IntegrationSeed(DomainModel):
    integration_id: UUID
    source: IngestionSource
    name: Annotated[str, Field(min_length=1, max_length=120)]
    secret_ref: Annotated[str, Field(pattern=r"^env:LUMA_INGEST_SECRET_[A-Z0-9_]{1,64}$")]


class BootstrapSpec(DomainModel):
    tenant_id: UUID
    slug: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")]
    name: Annotated[str, Field(min_length=1, max_length=120)]
    workspace_subject: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.@:\-]{1,128}$")]
    # Optional second person, so four-eyes reviews and action approvals can be tried.
    reviewer_subject: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.@:\-]{1,128}$")] | None = None
    resources: tuple[ResourceSeed, ...] = ()
    integrations: tuple[IntegrationSeed, ...] = ()


@dataclass(frozen=True)
class BootstrapResult:
    tenant_created: bool
    resources_created: int
    integrations_created: int
    grant_written: bool


def bootstrap(
    factory: sessionmaker[Session],
    spec: BootstrapSpec,
    *,
    now: datetime | None = None,
    workspace_token: str | None = None,
    tokens_file: Path | None = None,
    reviewer_token: str | None = None,
) -> BootstrapResult:
    if reviewer_token and reviewer_token == workspace_token:
        raise ValueError("reviewer token must differ from the workspace token")
    at = now or datetime.now(UTC)
    tenant_id = spec.tenant_id
    created_resources = created_integrations = 0
    with tenant_transaction(factory, tenant_id) as session:
        tenants = TenantRepository(session, tenant_id)
        tenant_created = tenants.get(tenant_id) is None
        if tenant_created:
            tenants.add(
                Tenant(
                    tenant_id=tenant_id,
                    slug=spec.slug,
                    name=spec.name,
                    policy_version=1,
                    created_at=at,
                )
            )
        resources = ResourceRepository(session, tenant_id)
        for seed in spec.resources:
            if resources.get(seed.resource_id) is None:
                resources.add(
                    Resource(
                        tenant_id=tenant_id,
                        resource_id=seed.resource_id,
                        provider=seed.provider,
                        external_id=seed.external_id,
                        name=seed.name,
                        environment=seed.environment,
                        criticality=seed.criticality,
                    )
                )
                created_resources += 1
        integrations = IntegrationRepository(session, tenant_id)
        for item in spec.integrations:
            if integrations.get(item.integration_id) is None:
                integrations.add(
                    Integration(
                        tenant_id=tenant_id,
                        integration_id=item.integration_id,
                        source=item.source,
                        name=item.name,
                        secret_ref=item.secret_ref,
                        created_at=at,
                    )
                )
                created_integrations += 1
    grant_written = False
    if workspace_token and tokens_file is not None:
        grants = [grant_for(workspace_token, tenant_id, spec.workspace_subject, {Role.RESPONDER})]
        if reviewer_token and spec.reviewer_subject:
            grants.append(
                grant_for(reviewer_token, tenant_id, spec.reviewer_subject, {Role.RESPONDER})
            )
        tokens_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(tokens_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps([grant.model_dump(mode="json") for grant in grants]))
        os.chmod(tokens_file, 0o640)
        grant_written = True
    return BootstrapResult(tenant_created, created_resources, created_integrations, grant_written)


def main() -> None:  # pragma: no cover - process entrypoint, exercised in the lab
    from luma.persistence import build_engine, build_session_factory

    spec_data = json.loads(Path(os.environ["LUMA_BOOTSTRAP_FILE"]).read_text(encoding="utf-8"))
    spec = BootstrapSpec.model_validate(spec_data, strict=False)
    factory = build_session_factory(build_engine(os.environ["LUMA_DATABASE_URL"]))
    tokens = os.getenv("LUMA_API_TOKENS_FILE")
    result = bootstrap(
        factory,
        spec,
        workspace_token=os.getenv("LUMA_WORKSPACE_TOKEN"),
        tokens_file=Path(tokens) if tokens else None,
        reviewer_token=os.getenv("LUMA_REVIEWER_TOKEN"),
    )
    print(
        f"tenant_created={result.tenant_created} resources_created={result.resources_created} "
        f"integrations_created={result.integrations_created} grant_written={result.grant_written}"
    )


if __name__ == "__main__":  # pragma: no cover
    main()

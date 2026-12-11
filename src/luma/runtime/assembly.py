"""Wire a production investigator from the operator configuration.

Every dependency is real: PostgreSQL stores, tenant-scoped resource resolution, per-tenant
connectors built from ``env:`` secret references, deterministic policies from the config file,
the reviewer, and the configured model provider behind the guard. Nothing here is a test double.
"""

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from luma.audit import AuditSink
from luma.connectors import Connector
from luma.connectors.loki import build_loki_connector
from luma.connectors.postgres import PostgresConnection, build_postgres_connector
from luma.connectors.prometheus import PrometheusConnection, build_prometheus_connector
from luma.connectors.ssh import SshConnection, build_ssh_connector
from luma.connectors.zabbix import ZabbixConnection, build_zabbix_connector, env_token_resolver
from luma.connectors.zabbix.settings import TokenResolver
from luma.domain import Resource
from luma.evidence import EvidenceEngine
from luma.evidence.redaction import register_secrets_from_environment
from luma.investigation import Investigator, PostgresInvestigationStore
from luma.models import GuardedModelClient, ModelClient
from luma.models.guard import TraceSink
from luma.models.settings import ModelSettings, build_model_client
from luma.persistence import ResourceRepository, tenant_transaction
from luma.policies import ToolPolicy
from luma.review import Reviewer
from luma.runtime.config import Connection, RuntimeConfig
from luma.runtime.sinks import LoggingAuditSink, LoggingTraceSink
from luma.tools import ConnectorRegistry, ToolBroker


class PostgresResourceResolver:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def resolve(self, tenant_id: UUID, resource_id: UUID) -> Resource | None:
        with tenant_transaction(self._factory, tenant_id) as session:
            return ResourceRepository(session, tenant_id).get(resource_id)


class ConfigPolicyStore:
    def __init__(self, config: RuntimeConfig) -> None:
        self._policies = {tenant.tenant_id: tenant.tool_policy() for tenant in config.tenants}

    def policy_for(self, tenant_id: UUID) -> ToolPolicy | None:
        return self._policies.get(tenant_id)


def build_connector(
    connection: Connection,
    resolve_token: TokenResolver,
) -> Connector:
    if isinstance(connection, SshConnection):
        return build_ssh_connector(connection, resolve_token)
    if isinstance(connection, PostgresConnection):
        return build_postgres_connector(connection, resolve_token)
    if isinstance(connection, ZabbixConnection):
        return build_zabbix_connector(connection, resolve_token)
    if isinstance(connection, PrometheusConnection):
        return build_prometheus_connector(connection, resolve_token)
    return build_loki_connector(connection, resolve_token)


def build_registry(config: RuntimeConfig, resolve_token: TokenResolver) -> ConnectorRegistry:
    registry = ConnectorRegistry()
    for tenant in config.tenants:
        for connection in tenant.connections():
            registry.register(tenant.tenant_id, build_connector(connection, resolve_token))
    return registry


@dataclass(frozen=True)
class Runtime:
    config: RuntimeConfig
    investigator: Investigator
    registry: ConnectorRegistry

    @property
    def tenant_ids(self) -> tuple[UUID, ...]:
        return tuple(tenant.tenant_id for tenant in self.config.tenants)

    @property
    def investigating_tenant_ids(self) -> tuple[UUID, ...]:
        return self.config.investigating_tenants()


def build_runtime(
    config: RuntimeConfig,
    factory: sessionmaker[Session],
    *,
    environ: Mapping[str, str] | None = None,
    model: ModelClient | None = None,
    audit: AuditSink | None = None,
    traces: TraceSink | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Runtime:
    source = os.environ if environ is None else environ
    register_secrets_from_environment(source)
    settings = ModelSettings.from_env(source)
    inner = model if model is not None else build_model_client(settings)
    registry = build_registry(config, env_token_resolver(source))
    resolver = PostgresResourceResolver(factory)
    store = PostgresInvestigationStore(factory)
    investigator = Investigator(
        model=GuardedModelClient(
            inner,
            traces=traces or LoggingTraceSink(),
            timeout_seconds=settings.timeout_seconds,
            clock=clock,
        ),
        broker=ToolBroker(
            registry, resolver, ConfigPolicyStore(config), audit or LoggingAuditSink(), clock=clock
        ),
        resources=resolver,
        engine=EvidenceEngine(clock=clock),
        store=store,
        reviewer=Reviewer(store),
        clock=clock,
    )
    return Runtime(config=config, investigator=investigator, registry=registry)

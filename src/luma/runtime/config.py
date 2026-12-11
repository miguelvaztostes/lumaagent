"""Operator configuration for a running Luma: tenants, their policies and their connectors.

The file holds no secrets, only ``env:`` references resolved at start-up. Anything missing or
malformed stops the process instead of running with a partial configuration.
"""

import json
from datetime import timedelta
from pathlib import Path
from typing import Annotated
from uuid import UUID

from pydantic import Field, field_validator

from luma.connectors.loki import LokiConnection
from luma.connectors.postgres import PostgresConnection
from luma.connectors.prometheus import PrometheusConnection
from luma.connectors.ssh import SshConnection
from luma.connectors.zabbix import ZabbixConnection
from luma.domain import Environment
from luma.domain.base import DomainModel
from luma.policies import ToolPolicy
from luma.tools import TOOLS

ToolName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]


class PolicyConfig(DomainModel):
    version: Annotated[int, Field(ge=1)] = 1
    allowed_tools: frozenset[ToolName] = frozenset(
        {"describe_resource", "describe_monitoring", "list_alerts", "query_metric", "query_logs"}
    )
    allowed_environments: frozenset[Environment] = frozenset(Environment)
    max_window_minutes: Annotated[int, Field(ge=5, le=7 * 24 * 60)] = 360

    @field_validator("allowed_tools")
    @classmethod
    def _known_tools(cls, value: frozenset[str]) -> frozenset[str]:
        unknown = sorted(value - TOOLS.keys())
        if unknown:
            raise ValueError(f"unknown tools in policy: {', '.join(unknown)}")
        return value


Connection = (
    ZabbixConnection | PrometheusConnection | LokiConnection | PostgresConnection | SshConnection
)


class FeatureFlags(DomainModel):
    """Per-tenant switches an operator flips without a deploy.

    ``investigate``: the worker runs this tenant's queue (off = jobs wait, nothing is lost).
    ``shadow``: Luma never writes to systems outside itself for this tenant (tickets, chat,
    remediation). Every outbound feature must check it; the pilot starts in shadow.
    """

    investigate: bool = True
    shadow: bool = True


class TenantConfig(DomainModel):
    tenant_id: UUID
    policy: PolicyConfig = Field(default_factory=PolicyConfig)
    flags: FeatureFlags = Field(default_factory=FeatureFlags)
    zabbix: ZabbixConnection | None = None
    prometheus: PrometheusConnection | None = None
    loki: LokiConnection | None = None
    postgres: PostgresConnection | None = None
    ssh: SshConnection | None = None

    def connections(self) -> list[Connection]:
        found: list[Connection | None] = [
            self.zabbix,
            self.prometheus,
            self.loki,
            self.postgres,
            self.ssh,
        ]
        items = [item for item in found if item is not None]
        for item in items:
            if item.tenant_id != self.tenant_id:
                raise ValueError("connector configuration belongs to another tenant")
        return items

    def providers(self) -> frozenset[str]:
        names = {
            "zabbix": self.zabbix,
            "prometheus": self.prometheus,
            "loki": self.loki,
            "postgres": self.postgres,
            "ssh": self.ssh,
        }
        return frozenset(name for name, value in names.items() if value is not None)

    def tool_policy(self) -> ToolPolicy:
        return ToolPolicy(
            tenant_id=self.tenant_id,
            version=self.policy.version,
            allowed_tools=self.policy.allowed_tools,
            allowed_providers=self.providers(),
            allowed_environments=self.policy.allowed_environments,
            max_window=timedelta(minutes=self.policy.max_window_minutes),
        )


class RuntimeConfig(DomainModel):
    tenants: Annotated[tuple[TenantConfig, ...], Field(min_length=1, max_length=500)]

    def tenant(self, tenant_id: UUID) -> TenantConfig | None:
        return next((t for t in self.tenants if t.tenant_id == tenant_id), None)

    def investigating_tenants(self) -> tuple[UUID, ...]:
        return tuple(t.tenant_id for t in self.tenants if t.flags.investigate)

    def is_shadow(self, tenant_id: UUID) -> bool:
        """Unknown tenants are treated as shadow: outbound writes fail closed."""
        tenant = self.tenant(tenant_id)
        return tenant is None or tenant.flags.shadow

    @classmethod
    def load(cls, path: str | Path) -> "RuntimeConfig":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        config = cls.model_validate(data, strict=False)
        ids = [tenant.tenant_id for tenant in config.tenants]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate tenant in runtime configuration")
        for tenant in config.tenants:
            tenant.connections()
        return config

"""T18: SSRF guard on connector destinations and per-tenant tool quotas."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr

from luma.audit import InMemoryAuditSink
from luma.connectors import MetricFixture, MockConnector
from luma.connectors.egress import check_destination
from luma.connectors.loki.client import LokiClient
from luma.connectors.prometheus.client import PrometheusClient
from luma.connectors.zabbix.client import ZabbixClient
from luma.domain import Criticality, Environment, InvestigationBudget, Resource
from luma.policies import DenyReason, ToolPolicy
from luma.tools import ConnectorRegistry, InvocationContext, TenantQuota, ToolBroker, ToolCall
from luma.tools import broker as broker_module

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TENANT_A, TENANT_B = uuid4(), uuid4()
HOST_A, HOST_B = uuid4(), uuid4()


class Resolver:
    def __init__(self) -> None:
        self.items = {
            HOST_A: self.make(TENANT_A, HOST_A),
            HOST_B: self.make(TENANT_B, HOST_B),
        }

    @staticmethod
    def make(tenant: UUID, resource_id: UUID) -> Resource:
        return Resource(
            tenant_id=tenant,
            resource_id=resource_id,
            provider="zabbix",
            external_id="web-01",
            name="web-01",
            environment=Environment.PRODUCTION,
            criticality=Criticality.HIGH,
        )

    def resolve(self, tenant_id: UUID, resource_id: UUID) -> Resource | None:
        return self.items.get(resource_id)


class Policies:
    def policy_for(self, tenant_id: UUID) -> ToolPolicy | None:
        return ToolPolicy(
            tenant_id=tenant_id,
            version=1,
            allowed_tools=frozenset({"query_metric"}),
            allowed_providers=frozenset({"zabbix"}),
            allowed_environments=frozenset({Environment.PRODUCTION}),
            max_window=timedelta(hours=1),
        )


class Wiring:
    def __init__(self, quota: TenantQuota | None = None) -> None:
        self.connector = MockConnector(
            mock_provider="zabbix",
            metrics={("web-01", "cpu.util"): MetricFixture("percent", (90.0,))},
            clock=lambda: NOW,
        )
        other = MockConnector(
            mock_provider="zabbix",
            metrics={("web-01", "cpu.util"): MetricFixture("percent", (1.0,))},
            clock=lambda: NOW,
        )
        registry = ConnectorRegistry()
        registry.register(TENANT_A, self.connector)
        registry.register(TENANT_B, other)
        self.audit = InMemoryAuditSink()
        self.broker = ToolBroker(
            registry, Resolver(), Policies(), self.audit, clock=lambda: NOW, quota=quota
        )


def context(tenant_id: UUID = TENANT_A) -> InvocationContext:
    return InvocationContext(
        tenant_id=tenant_id,
        investigation_id=uuid4(),
        principal="investigator",
        deadline=NOW + timedelta(minutes=3),
        budget=InvestigationBudget(max_tool_calls=20),
    )


def metric_call(resource_id: UUID = HOST_A) -> ToolCall:
    arguments: dict[str, Any] = {
        "metric": "cpu.util",
        "start": (NOW - timedelta(minutes=30)).isoformat(),
        "end": NOW.isoformat(),
    }
    return ToolCall(tool="query_metric", resource_id=resource_id, arguments=arguments)


TOKEN = SecretStr("t" * 40)

FORBIDDEN = [
    "169.254.169.254",
    "169.254.170.2",
    "[fd00:ec2::254]",
    "metadata.google.internal",
    "METADATA.GOOGLE.INTERNAL.",
    "0.0.0.0",
    "[::ffff:169.254.169.254]",
    "224.0.0.1",
    "[fe80::1]",
]


@pytest.mark.parametrize("host", FORBIDDEN)
def test_metadata_and_link_local_destinations_are_refused_everywhere(host: str) -> None:
    with pytest.raises(ValueError):
        ZabbixClient(f"https://{host}/api_jsonrpc.php", TOKEN)
    with pytest.raises(ValueError):
        PrometheusClient(f"https://{host}", TOKEN)
    with pytest.raises(ValueError):
        LokiClient(f"https://{host}", TOKEN)
    with pytest.raises(ValueError):  # not even in lab mode
        ZabbixClient(f"http://{host}/api_jsonrpc.php", TOKEN, allow_insecure_http=True)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "[::1]"])
def test_loopback_only_in_lab_mode(host: str) -> None:
    with pytest.raises(ValueError):
        PrometheusClient(f"https://{host}", TOKEN)
    PrometheusClient(f"http://{host}:9090", TOKEN, allow_insecure_http=True)


@pytest.mark.parametrize("host", ["10.0.0.5", "192.168.1.10", "zabbix.internal", "172.16.4.2"])
def test_private_monitoring_hosts_are_allowed(host: str) -> None:
    check_destination(host, label="zabbix")
    ZabbixClient(f"https://{host}/api_jsonrpc.php", TOKEN)


def test_tenant_quota_window() -> None:
    quota = TenantQuota(max_calls=2, window=timedelta(minutes=1))
    tenant = uuid4()
    assert quota.try_acquire(tenant, NOW)
    assert quota.try_acquire(tenant, NOW)
    assert not quota.try_acquire(tenant, NOW + timedelta(seconds=30))
    assert quota.try_acquire(uuid4(), NOW)  # other tenants are unaffected
    assert quota.try_acquire(tenant, NOW + timedelta(minutes=1))
    with pytest.raises(ValueError):
        TenantQuota(max_calls=0)


def test_broker_denies_over_quota_without_calling_the_connector() -> None:
    setup = Wiring(TenantQuota(max_calls=3))
    outcomes = [setup.broker.invoke(context(), metric_call()) for _ in range(5)]
    assert [o.decision.allowed for o in outcomes] == [True, True, True, False, False]
    assert outcomes[-1].decision.reason is DenyReason.TENANT_QUOTA_EXCEEDED
    assert len(setup.connector.calls) == 3
    assert setup.audit.entries[-1].reason is DenyReason.TENANT_QUOTA_EXCEEDED
    other = setup.broker.invoke(context(tenant_id=TENANT_B), metric_call(HOST_B))
    assert other.decision.allowed


def test_per_investigation_tracking_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(broker_module, "TRACKED_INVESTIGATIONS", 5)
    setup = Wiring()
    for _ in range(12):
        setup.broker.invoke(context(), metric_call())
    assert len(setup.broker._calls) == 5

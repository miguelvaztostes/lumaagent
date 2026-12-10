"""Zabbix adapter against a mock JSON-RPC server (no network, no real Zabbix)."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr

from luma.audit import InMemoryAuditSink
from luma.connectors import (
    Aggregation,
    AlertQuery,
    Capability,
    Connector,
    MetricQuery,
    ResultStatus,
    Target,
    TimeWindow,
)
from luma.connectors.zabbix import ZabbixClient, ZabbixConnector, ZabbixError, bucketize
from luma.domain import Criticality, Environment, InvestigationBudget, Resource
from luma.policies import ToolPolicy
from luma.tools import ConnectorRegistry, InvocationContext, ToolBroker, ToolCall

URL = "https://zabbix.lab.example/api_jsonrpc.php"
TOKEN = "lab-token-0123456789"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
T0 = int((NOW - timedelta(minutes=10)).timestamp())
TARGET = Target(provider="zabbix", external_id="lente-web-01")
WINDOW = TimeWindow(start=NOW - timedelta(minutes=10), end=NOW)

Handler = Callable[[dict[str, Any]], Any]


@dataclass
class FakeZabbix:
    version: str = "7.0.12"
    hosts: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "hostid": "10084",
                "host": "lente-web-01",
                "name": "Lente Web 01",
                "status": "0",
                "maintenance_status": "0",
            }
        ]
    )
    items: list[dict[str, Any]] = field(
        default_factory=lambda: [{"itemid": "4242", "value_type": "0", "units": "%"}]
    )
    history: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"clock": str(T0 + 10), "value": "90.0"},
            {"clock": str(T0 + 30), "value": "94.0"},
            {"clock": str(T0 + 130), "value": "97.5"},
            {"clock": str(T0 + 140), "value": "inf"},
        ]
    )
    trends: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"clock": str(T0), "value_avg": "50", "value_min": "10", "value_max": "99"}
        ]
    )
    problems: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "eventid": "9001",
                "name": "CPU high",
                "severity": "4",
                "clock": str(T0),
                "r_clock": "0",
            },
            {
                "eventid": "9000",
                "name": "Disk almost full",
                "severity": "5",
                "clock": str(T0 + 60),
                "r_clock": str(T0 + 120),
            },
        ]
    )
    overrides: dict[str, Handler] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content)
        method = body["method"]
        if method in self.overrides:
            result = self.overrides[method](body)
            if isinstance(result, httpx.Response):
                return result
        else:
            defaults: dict[str, Any] = {
                "apiinfo.version": self.version,
                "host.get": self.hosts,
                "item.get": self.items,
                "history.get": self.history,
                "trend.get": self.trends,
                "problem.get": self.problems,
            }
            result = defaults[method]
        return httpx.Response(200, json={"jsonrpc": "2.0", "result": result, "id": body["id"]})

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]


def make(
    fake: FakeZabbix | None = None, **client_kwargs: Any
) -> tuple[ZabbixConnector, FakeZabbix]:
    fake = fake or FakeZabbix()
    client = ZabbixClient(
        URL, SecretStr(TOKEN), transport=httpx.MockTransport(fake.handle), **client_kwargs
    )
    return ZabbixConnector(client, clock=lambda: NOW), fake


# -- client hardening ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://zabbix.lab.example/api_jsonrpc.php",
        "https://user:pass@zabbix.lab.example/api_jsonrpc.php",
        "https://zabbix.lab.example/api_jsonrpc.php?x=1",
        "https://zabbix.lab.example/other.php",
        "file:///etc/passwd",
        "zabbix.lab.example",
    ],
)
def test_client_rejects_unsafe_urls(url: str) -> None:
    with pytest.raises(ValueError):
        ZabbixClient(url, SecretStr(TOKEN))


def test_plain_http_only_when_explicitly_allowed_for_the_lab() -> None:
    ZabbixClient("http://zabbix:8080/api_jsonrpc.php", SecretStr(TOKEN), allow_insecure_http=True)


@pytest.mark.parametrize(
    "method", ["host.delete", "script.execute", "user.login", "item.update", "configuration.export"]
)
def test_only_allowlisted_read_methods_reach_the_network(method: str) -> None:
    connector, fake = make()
    client = connector._client
    with pytest.raises(ZabbixError, match="not allowlisted"):
        client.call(method, {})
    assert fake.requests == []


def test_bearer_token_is_sent_in_header_never_in_body() -> None:
    connector, fake = make()
    connector.describe_resource(TARGET)
    connector.health()

    host_request, version_request = fake.requests
    assert host_request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert "auth" not in fake.bodies()[0]
    assert TOKEN not in host_request.content.decode()
    assert "Authorization" not in version_request.headers
    assert TOKEN not in repr(connector._client._token)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, text="boom"),
        httpx.Response(302, headers={"Location": "https://evil.example/"}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=["not", "an", "envelope"]),
        httpx.Response(200, json={"jsonrpc": "2.0", "id": 1}),
        httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "error": {"code": -32602, "message": "Not authorised", "data": TOKEN},
                "id": 1,
            },
        ),
        httpx.Response(
            200, content=b'{"jsonrpc":"2.0","result":"' + b"x" * (5 * 1024 * 1024) + b'"}'
        ),
    ],
)
def test_server_failures_become_sanitized_errors(response: httpx.Response) -> None:
    fake = FakeZabbix(overrides={"host.get": lambda _: response})
    connector, _ = make(fake)
    result = connector.describe_resource(TARGET)

    assert result.status is ResultStatus.ERROR
    assert result.detail is not None
    assert TOKEN not in result.detail
    assert "Not authorised" not in result.detail
    assert "evil" not in result.detail


def test_timeouts_become_errors() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    client = ZabbixClient(URL, SecretStr(TOKEN), transport=httpx.MockTransport(slow))
    result = ZabbixConnector(client, clock=lambda: NOW).describe_resource(TARGET)
    assert result.status is ResultStatus.ERROR
    assert result.detail == "zabbix request timed out"


def test_transport_failures_become_errors() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client = ZabbixClient(URL, SecretStr(TOKEN), transport=httpx.MockTransport(broken))
    result = ZabbixConnector(client, clock=lambda: NOW).health()
    assert result.detail == "zabbix request failed"
    client.close()


# -- contract -----------------------------------------------------------------------------


def test_connector_satisfies_the_protocol_and_leaves_unsupported_capabilities() -> None:
    connector, _ = make()
    assert isinstance(connector, Connector)
    assert connector.query_logs(TARGET, WINDOW).status is ResultStatus.UNSUPPORTED
    assert connector.get_dependencies(TARGET).status is ResultStatus.UNSUPPORTED


@pytest.mark.parametrize(
    ("version", "status"),
    [
        ("7.0.12", ResultStatus.OK),
        ("7.4.1", ResultStatus.OK),
        ("8.0.0", ResultStatus.OK),
        ("8.2.3", ResultStatus.OK),
        ("6.4.20", ResultStatus.ERROR),
        ("6.0.30", ResultStatus.ERROR),
        ("9.0.0", ResultStatus.ERROR),
        ("garbage", ResultStatus.ERROR),
    ],
)
def test_health_validates_api_version(version: str, status: ResultStatus) -> None:
    connector, _ = make(FakeZabbix(version=version))
    result = connector.health()
    assert result.status is status
    if status is ResultStatus.OK:
        assert result.attributes == {"api_version": version}


def test_describe_resource_maps_host_state() -> None:
    connector, fake = make()
    result = connector.describe_resource(TARGET)

    assert result.status is ResultStatus.OK
    assert result.attributes["hostid"] == "10084"
    assert result.attributes["monitored"] == "yes"
    assert result.attributes["in_maintenance"] == "no"
    assert fake.bodies()[0]["params"]["filter"] == {"host": ["lente-web-01"]}


@pytest.mark.parametrize("hosts", [[], [{"hostid": "1"}, {"hostid": "2"}]])
def test_unknown_or_ambiguous_host_is_no_data(hosts: list[dict[str, Any]]) -> None:
    connector, _ = make(FakeZabbix(hosts=hosts))
    assert connector.describe_resource(TARGET).status is ResultStatus.NO_DATA
    assert connector.list_alerts(TARGET, AlertQuery(window=WINDOW)).status is ResultStatus.NO_DATA
    assert (
        connector.query_metric(TARGET, MetricQuery(metric="cpu.util", window=WINDOW)).status
        is ResultStatus.NO_DATA
    )


def test_list_alerts_maps_problems_and_flags_truncation() -> None:
    connector, fake = make()
    result = connector.list_alerts(TARGET, AlertQuery(window=WINDOW, limit=1))

    assert result.status is ResultStatus.OK
    assert result.truncated is True
    [alert] = result.alerts
    assert alert.external_id == "9001"
    assert alert.severity == "high"
    assert alert.resolved_at is None
    params = fake.bodies()[1]["params"]
    assert params["hostids"] == ["10084"]
    assert params["time_from"] == T0
    assert params["limit"] == 2

    full = connector.list_alerts(TARGET, AlertQuery(window=WINDOW))
    assert full.alerts[1].severity == "disaster"
    assert full.alerts[1].resolved_at == datetime.fromtimestamp(T0 + 120, tz=UTC)


def test_invalid_problem_records_are_errors_not_guesses() -> None:
    connector, _ = make(FakeZabbix(problems=[{"name": "no ids"}]))
    assert connector.list_alerts(TARGET, AlertQuery(window=WINDOW)).status is ResultStatus.ERROR
    connector, _ = make(FakeZabbix(overrides={"problem.get": lambda _: {"not": "a list"}}))
    assert connector.list_alerts(TARGET, AlertQuery(window=WINDOW)).status is ResultStatus.ERROR


def test_query_metric_reads_history_and_keeps_gaps_as_none() -> None:
    connector, fake = make()
    result = connector.query_metric(
        TARGET, MetricQuery(metric="cpu.util", window=WINDOW, step_seconds=60)
    )

    assert result.status is ResultStatus.OK
    assert result.unit == "%"
    assert result.attributes == {"source": "history"}
    values = [point.value for point in result.points]
    assert values[0] == pytest.approx(92.0)
    assert values[1] is None
    assert values[2] == pytest.approx(97.5)
    assert all(value is None for value in values[3:])
    assert len(values) == 10
    item_params = fake.bodies()[1]["params"]
    assert item_params["filter"] == {"key_": ["system.cpu.util"]}
    history_params = fake.bodies()[2]["params"]
    assert history_params["history"] == 0
    assert history_params["itemids"] == ["4242"]


def test_long_windows_read_trends_with_matching_field() -> None:
    connector, fake = make()
    window = TimeWindow(start=NOW - timedelta(days=2), end=NOW)
    result = connector.query_metric(
        TARGET,
        MetricQuery(
            metric="cpu.util", window=window, step_seconds=3_600, aggregation=Aggregation.MAX
        ),
    )

    assert fake.bodies()[2]["method"] == "trend.get"
    assert result.attributes == {"source": "trend"}
    assert result.status is ResultStatus.OK
    assert 99.0 in [point.value for point in result.points]


@pytest.mark.parametrize(
    ("fake", "detail"),
    [
        (FakeZabbix(items=[]), None),
        (
            FakeZabbix(items=[{"itemid": "1", "value_type": "4", "units": ""}]),
            "item is not numeric",
        ),
        (FakeZabbix(history=[]), None),
    ],
)
def test_missing_or_non_numeric_items_are_no_data(fake: FakeZabbix, detail: str | None) -> None:
    connector, _ = make(fake)
    result = connector.query_metric(TARGET, MetricQuery(metric="cpu.util", window=WINDOW))
    assert result.status is ResultStatus.NO_DATA
    assert result.points == ()
    assert result.detail == detail


def test_unmapped_metric_never_reaches_zabbix() -> None:
    connector, fake = make()
    result = connector.query_metric(TARGET, MetricQuery(metric="custom.thing", window=WINDOW))
    assert result.status is ResultStatus.NO_DATA
    assert result.detail == "metric not mapped for zabbix"
    assert fake.requests == []


def test_corrupt_samples_are_errors() -> None:
    connector, _ = make(FakeZabbix(history=[{"clock": "x", "value": "1"}]))
    result = connector.query_metric(TARGET, MetricQuery(metric="cpu.util", window=WINDOW))
    assert result.status is ResultStatus.ERROR
    assert result.detail == "invalid item data"


def test_bucketize_aggregations_and_point_cap() -> None:
    samples = [(T0 + offset, float(value)) for offset, value in ((0, 1), (10, 5), (20, 3))]
    start = datetime.fromtimestamp(T0, tz=UTC)
    end = start + timedelta(minutes=1)
    expected = {
        Aggregation.AVG: 3.0,
        Aggregation.MIN: 1.0,
        Aggregation.MAX: 5.0,
        Aggregation.LAST: 3.0,
        Aggregation.P95: 5.0,
    }
    for aggregation, value in expected.items():
        points, truncated = bucketize(samples, start, end, 60, aggregation)
        assert points[0].value == value
        assert truncated is False
    points, truncated = bucketize(samples, start, start + timedelta(days=7), 10, Aggregation.AVG)
    assert len(points) == 2_000
    assert truncated is True


# -- end to end through the Tool Broker ---------------------------------------------------

TENANT = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
HOST = UUID("aaaaaaaa-0000-4000-8000-000000000001")


class Resolver:
    def resolve(self, tenant_id: UUID, resource_id: UUID) -> Resource | None:
        if (tenant_id, resource_id) != (TENANT, HOST):
            return None
        return Resource(
            tenant_id=TENANT,
            resource_id=HOST,
            provider="zabbix",
            external_id="lente-web-01",
            name="lente-web-01",
            environment=Environment.PRODUCTION,
            criticality=Criticality.HIGH,
        )


class Policies:
    def policy_for(self, tenant_id: UUID) -> ToolPolicy | None:
        return ToolPolicy(
            tenant_id=TENANT,
            version=1,
            allowed_tools=frozenset({"query_metric", "list_alerts", "describe_resource"}),
            allowed_providers=frozenset({"zabbix"}),
            allowed_environments=frozenset({Environment.PRODUCTION}),
        )


def test_tool_broker_drives_the_zabbix_connector() -> None:
    connector, fake = make()
    registry = ConnectorRegistry()
    registry.register(TENANT, connector)
    broker = ToolBroker(registry, Resolver(), Policies(), InMemoryAuditSink(), clock=lambda: NOW)
    context = InvocationContext(
        tenant_id=TENANT,
        investigation_id=uuid4(),
        principal="investigator",
        deadline=NOW + timedelta(minutes=3),
        budget=InvestigationBudget(),
    )

    outcome = broker.invoke(
        context,
        ToolCall(
            tool="query_metric",
            resource_id=HOST,
            arguments={
                "metric": "cpu.util",
                "start": WINDOW.start.isoformat(),
                "end": WINDOW.end.isoformat(),
            },
        ),
    )
    assert outcome.decision.allowed
    assert outcome.result is not None
    assert outcome.result.status is ResultStatus.OK
    assert outcome.result.capability is Capability.QUERY_METRIC
    assert {body["method"] for body in fake.bodies()} == {"host.get", "item.get", "history.get"}


# -- per-tenant settings -------------------------------------------------------------------


def test_each_tenant_builds_its_connector_from_its_own_token_reference() -> None:
    from luma.connectors.zabbix import ZabbixConnection, build_zabbix_connector, env_token_resolver

    fake = FakeZabbix()
    resolver = env_token_resolver({"LUMA_CONNECTOR_SECRET_TENANT_A": "tenant-a-token-123456"})
    connection = ZabbixConnection(
        tenant_id=TENANT, url=URL, token_ref="env:LUMA_CONNECTOR_SECRET_TENANT_A"
    )
    connector = build_zabbix_connector(
        connection, resolver, transport=httpx.MockTransport(fake.handle)
    )
    connector.describe_resource(TARGET)
    assert fake.requests[0].headers["Authorization"] == "Bearer tenant-a-token-123456"

    missing = ZabbixConnection(tenant_id=TENANT, url=URL, token_ref="env:LUMA_CONNECTOR_SECRET_B")
    with pytest.raises(ValueError, match="not configured"):
        build_zabbix_connector(missing, resolver)


def test_token_references_are_restricted() -> None:
    from pydantic import ValidationError

    from luma.connectors.zabbix import ZabbixConnection, env_token_resolver

    with pytest.raises(ValidationError):
        ZabbixConnection(tenant_id=TENANT, url=URL, token_ref="env:DATABASE_PASSWORD")
    with pytest.raises(ValidationError):
        ZabbixConnection(tenant_id=TENANT, url=URL, token_ref="plain-token-value")
    resolver = env_token_resolver(
        {"DATABASE_PASSWORD": "x" * 40, "LUMA_CONNECTOR_SECRET_SHORT": "short"}
    )
    assert resolver("env:DATABASE_PASSWORD") is None
    assert resolver("env:LUMA_CONNECTOR_SECRET_SHORT") is None
    assert resolver("vault:LUMA_CONNECTOR_SECRET_X") is None

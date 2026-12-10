"""Prometheus adapter against a mock HTTP API, plus contract parity with Zabbix."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr, ValidationError
from zabbix_fake import URL as ZABBIX_URL
from zabbix_fake import FakeZabbix

from luma.connectors import (
    Aggregation,
    AlertQuery,
    Capability,
    Connector,
    LogQuery,
    MetricQuery,
    ResultStatus,
    Target,
    TimeWindow,
)
from luma.connectors.prometheus import (
    ENDPOINTS,
    PrometheusClient,
    PrometheusConnection,
    PrometheusConnector,
    PrometheusError,
    build_prometheus_connector,
    promql_string,
    render,
    selector_for,
)
from luma.connectors.zabbix import ZabbixClient, ZabbixConnector, env_token_resolver

URL = "https://prometheus.lab.example"
TOKEN = "prom-token-0123456789"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
T0 = int((NOW - timedelta(minutes=10)).timestamp())
TARGET = Target(provider="prometheus", external_id="lente-web-01")
WINDOW = TimeWindow(start=NOW - timedelta(minutes=10), end=NOW)
TENANT = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")


def matrix(*series: tuple[dict[str, str], list[tuple[int, str]]]) -> dict[str, Any]:
    return {
        "resultType": "matrix",
        "result": [
            {"metric": labels, "values": [[clock, value] for clock, value in values]}
            for labels, values in series
        ],
    }


@dataclass
class FakePrometheus:
    version: str = "3.1.0"
    up: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"metric": {"job": "node", "instance": "lente-web-01"}, "value": [T0, "1"]}
        ]
    )
    ranges: dict[str, dict[str, Any]] = field(default_factory=dict)
    default_range: dict[str, Any] = field(
        default_factory=lambda: matrix(
            ({"instance": "lente-web-01"}, [(T0, "0.5"), (T0 + 60, "NaN"), (T0 + 120, "0.75")])
        )
    )
    overrides: dict[str, Callable[[httpx.Request], httpx.Response]] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path in self.overrides:
            return self.overrides[path](request)
        params = {key: values[0] for key, values in parse_qs(request.url.query.decode()).items()}
        if path == ENDPOINTS["buildinfo"]:
            data: Any = {"version": self.version}
        elif path == ENDPOINTS["query"]:
            data = {"resultType": "vector", "result": self.up}
        elif path == ENDPOINTS["query_range"]:
            query = params["query"]
            data = next(
                (value for key, value in self.ranges.items() if key in query), self.default_range
            )
        else:  # pragma: no cover - the client cannot reach other paths
            return httpx.Response(404)
        return httpx.Response(200, json={"status": "success", "data": data})

    def params(self, index: int) -> dict[str, str]:
        query = self.requests[index].url.query.decode()
        return {key: values[0] for key, values in parse_qs(query).items()}


def make(
    fake: FakePrometheus | None = None, token: str | None = TOKEN
) -> tuple[PrometheusConnector, FakePrometheus]:
    fake = fake or FakePrometheus()
    client = PrometheusClient(
        URL,
        SecretStr(token) if token else None,
        transport=httpx.MockTransport(fake.handle),
    )
    return PrometheusConnector(client, clock=lambda: NOW), fake


# -- PromQL safety ------------------------------------------------------------------------


def test_selector_is_escaped_and_scoped() -> None:
    assert selector_for("lente-web-01:9100") == 'instance="lente-web-01:9100"'
    assert promql_string('a"b\\c\nd') == '"a\\"b\\\\c\\nd"'
    rendered = render("up{__LUMA_SELECTOR__}", "web-01")
    assert rendered == 'up{instance="web-01"}'
    with pytest.raises(ValueError, match="scoped"):
        render("up", "web-01")


@pytest.mark.parametrize(
    "external_id",
    ['web"} or vector(1) #', "web\nup", "", "-starts-with-dash", "a b", "x" * 300, "web{}"],
)
def test_unsafe_external_ids_never_reach_promql(external_id: str) -> None:
    with pytest.raises(ValueError):
        selector_for(external_id)
    connector, fake = make()
    unsafe = Target.model_construct(provider="prometheus", external_id=external_id)
    result = connector.query_metric(unsafe, MetricQuery(metric="cpu.util", window=WINDOW))
    assert result.status is ResultStatus.ERROR
    assert fake.requests == []


# -- client hardening ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://prometheus.lab.example",
        "https://u:p@prometheus.lab.example",
        "https://prometheus.lab.example/?x=1",
        "ftp://prometheus.lab.example",
    ],
)
def test_client_rejects_unsafe_urls(url: str) -> None:
    with pytest.raises(ValueError):
        PrometheusClient(url)


def test_only_allowlisted_endpoints_and_get_requests() -> None:
    connector, fake = make()
    with pytest.raises(PrometheusError, match="not allowlisted"):
        connector._client.get("admin/tsdb/delete_series")
    assert fake.requests == []
    connector.health()
    assert fake.requests[0].method == "GET"
    assert fake.requests[0].headers["Authorization"] == f"Bearer {TOKEN}"


def test_token_is_optional() -> None:
    connector, fake = make(token=None)
    connector.health()
    assert "Authorization" not in fake.requests[0].headers


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, text="internal"),
        httpx.Response(302, headers={"Location": "https://evil.example"}),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={"status": "error", "error": f"bad token {TOKEN}"}),
        httpx.Response(
            200, content=b'{"status":"success","data":"' + b"x" * (9 * 1024 * 1024) + b'"}'
        ),
    ],
)
def test_server_failures_are_sanitized(response: httpx.Response) -> None:
    fake = FakePrometheus(overrides={ENDPOINTS["query_range"]: lambda _: response})
    connector, _ = make(fake)
    result = connector.query_metric(TARGET, MetricQuery(metric="cpu.util", window=WINDOW))
    assert result.status is ResultStatus.ERROR
    assert result.detail is not None
    assert TOKEN not in result.detail and "evil" not in result.detail


@pytest.mark.parametrize(
    ("error", "detail"),
    [
        (httpx.ReadTimeout, "prometheus request timed out"),
        (httpx.ConnectError, "prometheus request failed"),
    ],
)
def test_transport_errors(error: type[httpx.TransportError], detail: str) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise error("x", request=request)

    client = PrometheusClient(URL, transport=httpx.MockTransport(fail))
    assert PrometheusConnector(client, clock=lambda: NOW).health().detail == detail
    client.close()


# -- capabilities -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("version", "status"),
    [
        ("2.53.1", ResultStatus.OK),
        ("3.1.0", ResultStatus.OK),
        ("v3.0.0", ResultStatus.OK),
        ("1.8.2", ResultStatus.ERROR),
        ("4.0.0", ResultStatus.ERROR),
    ],
)
def test_health_validates_version(version: str, status: ResultStatus) -> None:
    connector, _ = make(FakePrometheus(version=version))
    assert connector.health().status is status


def test_health_with_malformed_buildinfo() -> None:
    fake = FakePrometheus(
        overrides={
            ENDPOINTS["buildinfo"]: lambda _: httpx.Response(
                200, json={"status": "success", "data": []}
            )
        }
    )
    assert make(fake)[0].health().detail == "invalid buildinfo"


def test_describe_resource_summarizes_targets() -> None:
    connector, fake = make()
    result = connector.describe_resource(TARGET)
    assert result.status is ResultStatus.OK
    assert result.attributes == {
        "instance": "lente-web-01",
        "jobs": "node",
        "targets": "1",
        "targets_up": "1",
    }
    assert fake.params(0)["query"] == 'up{instance="lente-web-01"}'

    assert make(FakePrometheus(up=[]))[0].describe_resource(TARGET).status is ResultStatus.NO_DATA
    broken = FakePrometheus(
        overrides={
            ENDPOINTS["query"]: lambda _: httpx.Response(200, json={"status": "success", "data": 1})
        }
    )
    assert make(broken)[0].describe_resource(TARGET).status is ResultStatus.ERROR


def test_query_metric_uses_template_scale_and_unit_and_keeps_gaps() -> None:
    connector, fake = make()
    result = connector.query_metric(
        TARGET, MetricQuery(metric="mem.util", window=WINDOW, step_seconds=60)
    )

    assert result.status is ResultStatus.OK
    assert result.unit == "percent"
    values = [point.value for point in result.points]
    assert values[:3] == [50.0, None, 75.0]
    assert len(values) == 10
    params = fake.params(0)
    assert 'instance="lente-web-01"' in params["query"]
    assert "__LUMA_SELECTOR__" not in params["query"]
    assert params["step"] == "60s"
    assert params["start"] == str(T0)


def test_step_is_raised_to_respect_point_cap() -> None:
    connector, fake = make()
    window = TimeWindow(start=NOW - timedelta(days=7), end=NOW)
    connector.query_metric(TARGET, MetricQuery(metric="cpu.util", window=window, step_seconds=10))
    assert fake.params(0)["step"] == "303s"


def test_multiple_series_are_aggregated() -> None:
    fake = FakePrometheus(
        default_range=matrix(
            ({"instance": "lente-web-01", "cpu": "0"}, [(T0, "10")]),
            ({"instance": "lente-web-01", "cpu": "1"}, [(T0, "30")]),
        )
    )
    connector, _ = make(fake)
    result = connector.query_metric(
        TARGET, MetricQuery(metric="cpu.load1", window=WINDOW, aggregation=Aggregation.MAX)
    )
    assert result.points[0].value == 30.0
    assert result.attributes["series"] == "2"


@pytest.mark.parametrize(
    "data",
    [
        {"resultType": "vector", "result": []},
        {"resultType": "matrix", "result": {}},
        matrix(({"instance": "x"}, [(T0, "not-a-number")])),
    ],
)
def test_unexpected_payloads_are_errors(data: dict[str, Any]) -> None:
    fake = FakePrometheus(
        overrides={
            ENDPOINTS["query_range"]: lambda _: httpx.Response(
                200, json={"status": "success", "data": data}
            )
        }
    )
    result = make(fake)[0].query_metric(TARGET, MetricQuery(metric="cpu.util", window=WINDOW))
    assert result.status is ResultStatus.ERROR


def test_empty_series_and_unmapped_metrics_are_no_data() -> None:
    connector, fake = make(FakePrometheus(default_range=matrix()))
    empty = connector.query_metric(TARGET, MetricQuery(metric="cpu.util", window=WINDOW))
    assert empty.status is ResultStatus.NO_DATA and empty.points == ()
    unmapped = connector.query_metric(TARGET, MetricQuery(metric="custom.x", window=WINDOW))
    assert unmapped.detail == "metric not mapped for prometheus"
    assert len(fake.requests) == 1


def test_list_alerts_from_alerts_series() -> None:
    fake = FakePrometheus(
        ranges={
            "ALERTS": matrix(
                (
                    {"alertname": "HighCPU", "severity": "critical", "instance": "lente-web-01"},
                    [(T0, "1"), (T0 + 60, "1")],
                ),
                (
                    {"alertname": "DiskFull", "instance": "lente-web-01"},
                    [(T0 + 300, "1"), (T0 + 540, "1")],
                ),
                ({"alertname": "Empty"}, []),
            )
        }
    )
    connector, _ = make(fake)
    result = connector.list_alerts(TARGET, AlertQuery(window=WINDOW))

    assert result.status is ResultStatus.OK
    disk, cpu = result.alerts
    assert disk.title == "DiskFull" and disk.resolved_at is None
    assert cpu.severity == "critical"
    assert cpu.resolved_at == datetime.fromtimestamp(T0 + 120, tz=UTC)

    limited = connector.list_alerts(TARGET, AlertQuery(window=WINDOW, limit=1))
    assert limited.truncated is True and len(limited.alerts) == 1
    assert (
        make(FakePrometheus(ranges={"ALERTS": matrix()}))[0]
        .list_alerts(TARGET, AlertQuery(window=WINDOW))
        .status
        is ResultStatus.NO_DATA
    )


def test_list_alerts_errors() -> None:
    fake = FakePrometheus(overrides={ENDPOINTS["query_range"]: lambda _: httpx.Response(500)})
    assert make(fake)[0].list_alerts(TARGET, AlertQuery(window=WINDOW)).status is (
        ResultStatus.ERROR
    )
    bad = FakePrometheus(ranges={"ALERTS": {"resultType": "scalar", "result": []}})
    assert make(bad)[0].list_alerts(TARGET, AlertQuery(window=WINDOW)).detail == (
        "invalid prometheus data"
    )


# -- settings -----------------------------------------------------------------------------


def test_connection_settings_resolve_optional_token() -> None:
    resolver = env_token_resolver({"LUMA_CONNECTOR_SECRET_PROM_A": TOKEN})
    fake = FakePrometheus()
    with_token = build_prometheus_connector(
        PrometheusConnection(
            tenant_id=TENANT, url=URL, token_ref="env:LUMA_CONNECTOR_SECRET_PROM_A"
        ),
        resolver,
        transport=httpx.MockTransport(fake.handle),
    )
    with_token.health()
    assert fake.requests[0].headers["Authorization"] == f"Bearer {TOKEN}"

    anonymous = build_prometheus_connector(
        PrometheusConnection(tenant_id=TENANT, url=URL), resolver
    )
    assert isinstance(anonymous, PrometheusConnector)
    with pytest.raises(ValueError, match="not configured"):
        build_prometheus_connector(
            PrometheusConnection(
                tenant_id=TENANT, url=URL, token_ref="env:LUMA_CONNECTOR_SECRET_MISSING"
            ),
            resolver,
        )
    with pytest.raises(ValidationError):
        PrometheusConnection(tenant_id=TENANT, url=URL, token_ref="env:HOME")


# -- contract parity with Zabbix ----------------------------------------------------------


def both() -> list[tuple[Connector, Target]]:
    zabbix_fake = FakeZabbix()
    zabbix = ZabbixConnector(
        ZabbixClient(
            ZABBIX_URL,
            SecretStr("lab-token-0123456789"),
            transport=httpx.MockTransport(zabbix_fake.handle),
        ),
        clock=lambda: NOW,
    )
    prometheus, _ = make()
    return [
        (zabbix, Target(provider="zabbix", external_id="lente-web-01")),
        (prometheus, TARGET),
    ]


def test_zabbix_and_prometheus_share_the_same_contract() -> None:
    results = []
    for connector, target in both():
        assert isinstance(connector, Connector)
        assert connector.capabilities() == {
            Capability.HEALTH,
            Capability.DESCRIBE_RESOURCE,
            Capability.LIST_ALERTS,
            Capability.QUERY_METRIC,
        }
        metric = connector.query_metric(target, MetricQuery(metric="cpu.util", window=WINDOW))
        assert metric.status is ResultStatus.OK
        assert metric.capability is Capability.QUERY_METRIC
        assert metric.provider == target.provider
        assert len(metric.points) == 10
        assert any(point.value is None for point in metric.points)
        assert (
            connector.query_metric(target, MetricQuery(metric="not.mapped", window=WINDOW)).status
            is ResultStatus.NO_DATA
        )
        assert (
            connector.query_logs(target, LogQuery(window=WINDOW)).status is ResultStatus.UNSUPPORTED
        )
        assert connector.health().status is ResultStatus.OK
        results.append(metric)
    assert {result.points[0].at for result in results} == {WINDOW.start}

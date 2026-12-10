"""Loki adapter against a mock HTTP API: templates, escaping, limits and failure mapping."""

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

from luma.connectors import (
    AlertQuery,
    Capability,
    Connector,
    LogQuery,
    ResultStatus,
    Target,
    TimeWindow,
)
from luma.connectors.loki import (
    DEFAULT_LOG_CATALOG,
    LokiClient,
    LokiConnection,
    LokiConnector,
    LokiError,
    build_loki_connector,
    clean_message,
    is_supported_version,
    render,
    selector_for,
)
from luma.domain import Criticality, Environment, Resource
from luma.evidence import EvidenceEngine
from luma.tools.registry import TOOLS, QueryLogsArguments

URL = "https://grafana.lab.example/api/datasources/proxy/uid/loki-main"
TOKEN = "loki-token-0123456789"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
WINDOW = TimeWindow(start=NOW - timedelta(minutes=10), end=NOW)
TARGET = Target(provider="loki", external_id="lente-web-01")
TENANT = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")


def ns(moment: datetime) -> str:
    return str(int(moment.timestamp() * 1_000_000_000))


def streams(*items: tuple[dict[str, str], list[tuple[datetime, str]]]) -> dict[str, Any]:
    return {
        "status": "success",
        "data": {
            "resultType": "streams",
            "result": [
                {"stream": labels, "values": [[ns(at), line] for at, line in values]}
                for labels, values in items
            ],
        },
    }


@dataclass
class FakeLoki:
    version: str = "3.4.2"
    series: list[dict[str, str]] = field(
        default_factory=lambda: [{"host": "lente-web-01", "job": "nginx"}]
    )
    logs: dict[str, Any] = field(
        default_factory=lambda: streams(
            (
                {"host": "lente-web-01", "level": "error"},
                [
                    (NOW - timedelta(minutes=2), "upstream timed out after 3000ms (req 41)"),
                    (NOW - timedelta(minutes=1), "upstream timed out after 3125ms (req 97)"),
                ],
            ),
            (
                {"host": "lente-web-01"},
                [(NOW - timedelta(minutes=5), "fatal: worker 7 exited\x1b[31m")],
            ),
        )
    )
    overrides: dict[str, Callable[[httpx.Request], httpx.Response]] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/api/datasources/proxy/uid/loki-main")
        for suffix, override in self.overrides.items():
            if path.endswith(suffix):
                return override(request)
        if path == "/loki/api/v1/status/buildinfo":
            return httpx.Response(200, json={"version": self.version})
        if path == "/loki/api/v1/series":
            return httpx.Response(200, json={"status": "success", "data": self.series})
        if path == "/loki/api/v1/query_range":
            return httpx.Response(200, json=self.logs)
        return httpx.Response(404)

    def params(self, index: int = -1) -> dict[str, list[str]]:
        return parse_qs(self.requests[index].url.query.decode())


def connector(fake: FakeLoki, **kwargs: Any) -> LokiConnector:
    client = LokiClient(
        URL,
        SecretStr(TOKEN),
        org_id="tenant-a",
        transport=httpx.MockTransport(fake.handle),
    )
    return LokiConnector(client, clock=lambda: NOW, **kwargs)


def test_implements_connector_protocol_with_log_capabilities() -> None:
    loki = connector(FakeLoki())
    assert isinstance(loki, Connector)
    assert loki.capabilities() == {
        Capability.HEALTH,
        Capability.DESCRIBE_RESOURCE,
        Capability.QUERY_LOGS,
    }
    assert loki.list_alerts(TARGET, AlertQuery(window=WINDOW)).status is ResultStatus.UNSUPPORTED


def test_health_accepts_only_loki_2_and_3() -> None:
    assert connector(FakeLoki()).health().attributes == {"version": "3.4.2"}
    for version, ok in (("2.9.10", True), ("v3.0.0", True), ("1.6.1", False), ("x", False)):
        assert is_supported_version(version) is ok
    result = connector(FakeLoki(version="1.6.0")).health()
    assert result.status is ResultStatus.ERROR
    assert result.detail == "unsupported loki version"


def test_requests_carry_token_org_and_get_only() -> None:
    fake = FakeLoki()
    connector(fake).query_logs(TARGET, LogQuery(window=WINDOW))
    request = fake.requests[-1]
    assert request.method == "GET"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.headers["X-Scope-OrgID"] == "tenant-a"


def test_query_logs_uses_template_with_escaped_selector() -> None:
    fake = FakeLoki()
    result = connector(fake).query_logs(TARGET, LogQuery(window=WINDOW, limit=50))
    params = fake.params()
    assert params["query"] == [
        '{host="lente-web-01"} |~ "(?i)(error|exception|fatal|panic|critical|traceback)"'
    ]
    assert params["limit"] == ["50"]
    assert params["direction"] == ["backward"]
    assert params["start"] == [ns(WINDOW.start)]
    assert result.status is ResultStatus.OK
    assert [line.level for line in result.log_lines] == [None, "error", "error"]
    assert result.log_lines[0].message == "fatal: worker 7 exited [31m"
    assert result.log_lines == tuple(sorted(result.log_lines, key=lambda line: line.at))
    assert result.truncated is False


def test_unknown_template_is_unsupported_without_calling_loki() -> None:
    fake = FakeLoki()
    result = connector(fake).query_logs(TARGET, LogQuery(window=WINDOW, template="drop_table"))
    assert result.status is ResultStatus.UNSUPPORTED
    assert fake.requests == []


def test_injection_in_external_id_is_refused() -> None:
    with pytest.raises(ValueError, match="unsafe external id"):
        selector_for('x"} |= "" or {job=~".+')
    with pytest.raises(ValueError, match="unsafe target label"):
        selector_for("host-1", "host=~")
    with pytest.raises(ValueError):
        render('{job=~".+"}', "host-1")
    fake = FakeLoki()
    result = connector(fake).query_logs(
        Target(provider="loki", external_id="bad host"), LogQuery(window=WINDOW)
    )
    assert result.status is ResultStatus.ERROR
    assert fake.requests == []


def test_every_catalog_template_is_scoped_to_the_target() -> None:
    for template in DEFAULT_LOG_CATALOG.values():
        rendered = render(template, "lente-web-01")
        assert rendered.startswith('{host="lente-web-01"}')


def test_custom_label_is_validated_at_construction() -> None:
    with pytest.raises(ValueError):
        connector(FakeLoki(), target_label="bad label")
    fake = FakeLoki()
    connector(fake, target_label="instance").query_logs(TARGET, LogQuery(window=WINDOW))
    assert fake.params()["query"][0].startswith('{instance="lente-web-01"}')


def test_no_lines_is_no_data_and_full_page_is_truncated() -> None:
    empty = connector(FakeLoki(logs=streams())).query_logs(TARGET, LogQuery(window=WINDOW))
    assert empty.status is ResultStatus.NO_DATA
    assert empty.log_lines == ()
    full = connector(FakeLoki()).query_logs(TARGET, LogQuery(window=WINDOW, limit=2))
    assert full.truncated is True
    assert len(full.log_lines) == 2


def test_lines_outside_window_and_blank_lines_are_dropped() -> None:
    fake = FakeLoki(
        logs=streams(
            (
                {"host": "lente-web-01"},
                [
                    (NOW - timedelta(hours=2), "old error"),
                    (NOW - timedelta(minutes=1), "   \t "),
                    (NOW - timedelta(minutes=1), "new error"),
                ],
            )
        )
    )
    result = connector(fake).query_logs(TARGET, LogQuery(window=WINDOW))
    assert [line.message for line in result.log_lines] == ["new error"]


@pytest.mark.parametrize(
    ("override", "detail"),
    [
        (lambda _: httpx.Response(500, text="secret stack"), "unexpected http status"),
        (lambda _: httpx.Response(302, headers={"Location": "https://evil"}), "unexpected"),
        (lambda _: httpx.Response(200, text="not json"), "invalid json"),
        (lambda _: httpx.Response(200, json={"status": "error"}), "rejected"),
        (
            lambda _: httpx.Response(
                200, json={"status": "success", "data": {"resultType": "matrix", "result": []}}
            ),
            "invalid loki data",
        ),
        (
            lambda _: httpx.Response(
                200,
                json={"status": "success", "data": {"resultType": "streams", "result": [{}, 1]}},
            ),
            "invalid loki data",
        ),
    ],
)
def test_failures_are_sanitized_errors(
    override: Callable[[httpx.Request], httpx.Response], detail: str
) -> None:
    fake = FakeLoki(overrides={"query_range": override})
    result = connector(fake).query_logs(TARGET, LogQuery(window=WINDOW))
    assert result.status is ResultStatus.ERROR
    assert detail in (result.detail or "")
    assert "secret" not in (result.detail or "")
    assert TOKEN not in result.model_dump_json()


def test_timeout_and_transport_errors_are_sanitized() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {URL}", request=request)

    for handler, detail in ((timeout, "timed out"), (broken, "request failed")):
        result = connector(FakeLoki(overrides={"buildinfo": handler})).health()
        assert result.status is ResultStatus.ERROR
        assert detail in (result.detail or "")
        assert URL not in (result.detail or "")


def test_oversized_response_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("luma.connectors.loki.client.MAX_RESPONSE_BYTES", 64)
    result = connector(FakeLoki()).query_logs(TARGET, LogQuery(window=WINDOW))
    assert result.status is ResultStatus.ERROR
    assert "size limit" in (result.detail or "")


def test_health_rejects_invalid_buildinfo() -> None:
    fake = FakeLoki(overrides={"buildinfo": lambda _: httpx.Response(200, json=[1])})
    assert connector(fake).health().detail == "loki returned an invalid document"
    fake = FakeLoki(overrides={"buildinfo": lambda _: httpx.Response(200, json={})})
    assert connector(fake).health().detail == "invalid buildinfo"


def test_describe_resource_summarizes_streams() -> None:
    fake = FakeLoki(series=[{"host": "lente-web-01", "job": "nginx"}, {"host": "lente-web-01"}])
    result = connector(fake).describe_resource(TARGET)
    assert result.status is ResultStatus.OK
    assert result.attributes["streams"] == "2"
    assert result.attributes["jobs"] == "nginx"
    assert fake.params()["match[]"] == ['{host="lente-web-01"}']
    assert connector(FakeLoki(series=[])).describe_resource(TARGET).status is ResultStatus.NO_DATA
    bad = FakeLoki(
        overrides={"series": lambda _: httpx.Response(200, json={"status": "success", "data": 1})}
    )
    assert connector(bad).describe_resource(TARGET).status is ResultStatus.ERROR
    down = FakeLoki(overrides={"series": lambda _: httpx.Response(503)})
    assert connector(down).describe_resource(TARGET).status is ResultStatus.ERROR


def test_client_refuses_unsafe_urls_and_endpoints() -> None:
    for url in ("ftp://x.example", "http://loki.example", "https://u:p@loki.example", "/rel"):
        with pytest.raises(ValueError):
            LokiClient(url)
    with pytest.raises(ValueError):
        LokiClient(URL, org_id="a b")
    LokiClient("http://loki.lab:3100", allow_insecure_http=True).close()
    client = LokiClient(URL, transport=httpx.MockTransport(FakeLoki().handle))
    with pytest.raises(LokiError, match="allowlisted"):
        client.get("delete_series")
    client.close()


def test_clean_message_removes_control_characters() -> None:
    assert clean_message("a\x00b\r\nc‮d") == "a b c d"
    assert len(clean_message("x" * 5_000)) == 1_000


def test_settings_resolve_token_server_side(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = LokiConnection(
        tenant_id=TENANT,
        url=URL,
        token_ref="env:LUMA_CONNECTOR_SECRET_LOKI_A",
        org_id="tenant-a",
    )
    fake = FakeLoki()
    built = build_loki_connector(
        connection,
        lambda ref: TOKEN if ref == "env:LUMA_CONNECTOR_SECRET_LOKI_A" else None,
        transport=httpx.MockTransport(fake.handle),
    )
    assert built.health().status is ResultStatus.OK
    assert fake.requests[-1].headers["Authorization"] == f"Bearer {TOKEN}"
    with pytest.raises(ValueError, match="not configured"):
        build_loki_connector(connection, lambda _: None)
    anonymous = LokiConnection(tenant_id=TENANT, url=URL)
    assert isinstance(build_loki_connector(anonymous, lambda _: None), LokiConnector)
    with pytest.raises(ValidationError):
        LokiConnection(tenant_id=TENANT, url=URL, token_ref="file:/etc/shadow")
    with pytest.raises(ValidationError):
        LokiConnection(tenant_id=TENANT, url=URL, target_label="host=~")
    assert "LOKI_A" not in repr(monkeypatch)


def test_query_logs_tool_schema_is_closed() -> None:
    spec = TOOLS["query_logs"]
    assert spec.capability is Capability.QUERY_LOGS
    schema = QueryLogsArguments.model_json_schema()
    assert schema.get("additionalProperties") is False
    with pytest.raises(ValidationError):
        QueryLogsArguments.model_validate(
            {"start": WINDOW.start, "end": WINDOW.end, "logql": '{job=~".+"}'}
        )
    with pytest.raises(ValidationError):
        QueryLogsArguments.model_validate(
            {"start": WINDOW.start, "end": WINDOW.end, "template": "Errors; drop"}
        )
    args = QueryLogsArguments(start=WINDOW.start, end=WINDOW.end, template="timeouts", limit=5)
    fake = FakeLoki()
    result = spec.dispatch(connector(fake), TARGET, args)
    assert result.capability is Capability.QUERY_LOGS
    assert fake.params()["limit"] == ["5"]


def test_log_evidence_summarizes_patterns_and_redacts() -> None:
    resource = Resource(
        tenant_id=TENANT,
        resource_id=UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
        provider="loki",
        external_id="lente-web-01",
        name="lente-web-01",
        environment=Environment.PRODUCTION,
        criticality=Criticality.HIGH,
    )
    fake = FakeLoki(
        logs=streams(
            (
                {"host": "lente-web-01", "level": "error"},
                [
                    (NOW - timedelta(minutes=3), "login failed password=hunter2 for 10.0.0.1"),
                    (NOW - timedelta(minutes=2), "upstream timed out after 3000ms"),
                    (NOW - timedelta(minutes=1), "upstream timed out after 3125ms"),
                ],
            )
        )
    )
    result = connector(fake).query_logs(TARGET, LogQuery(window=WINDOW))
    evidence = EvidenceEngine(clock=lambda: NOW).build(
        tenant_id=TENANT,
        investigation_id=UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc"),
        resource=resource,
        tool="query_logs",
        tool_version=1,
        arguments={"template": "errors"},
        result=result,
        window=(WINDOW.start, WINDOW.end),
    )
    assert evidence.summary.startswith("3 linha(s) de log")
    assert '2x "upstream timed out after <n>ms"' in evidence.summary
    assert "hunter2" not in evidence.summary
    empty = connector(FakeLoki(logs=streams())).query_logs(TARGET, LogQuery(window=WINDOW))
    none = EvidenceEngine(clock=lambda: NOW).build(
        tenant_id=TENANT,
        investigation_id=UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc"),
        resource=resource,
        tool="query_logs",
        tool_version=1,
        arguments={"template": "errors"},
        result=empty,
    )
    assert "Ausencia de logs nao prova saude" in none.summary

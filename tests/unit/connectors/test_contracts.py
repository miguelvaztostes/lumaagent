from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from luma.connectors import (
    AlertQuery,
    AlertSummary,
    BaseConnector,
    Capability,
    Connector,
    ConnectorResult,
    DataPoint,
    LogQuery,
    MetricFixture,
    MetricQuery,
    MockConnector,
    ResultStatus,
    Target,
    TimeWindow,
)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TARGET = Target(provider="mock", external_id="web-01")
WINDOW = TimeWindow(start=NOW - timedelta(minutes=5), end=NOW)


def test_base_connector_reports_every_capability_as_unsupported() -> None:
    connector = BaseConnector("zabbix", clock=lambda: NOW)
    assert isinstance(connector, Connector)
    assert connector.capabilities() == frozenset()
    results = [
        connector.health(),
        connector.describe_resource(TARGET),
        connector.list_alerts(TARGET, AlertQuery(window=WINDOW)),
        connector.query_metric(TARGET, MetricQuery(metric="cpu.util", window=WINDOW)),
        connector.query_logs(TARGET, LogQuery(window=WINDOW)),
        connector.query_traces(TARGET, WINDOW),
        connector.list_changes(TARGET, WINDOW),
        connector.get_dependencies(TARGET),
        connector.describe_monitoring(TARGET),
        connector.query_diagnostic(TARGET, "connections"),
    ]
    assert {result.status for result in results} == {ResultStatus.UNSUPPORTED}
    assert {result.capability for result in results} == set(Capability)
    assert all(not result.points and not result.alerts for result in results)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (NOW, NOW),
        (NOW, NOW - timedelta(seconds=1)),
        (NOW - timedelta(days=8), NOW),
        (datetime(2026, 12, 10, 11, 0), NOW),
    ],
)
def test_time_window_rejects_empty_inverted_huge_or_naive(start: datetime, end: datetime) -> None:
    with pytest.raises(ValidationError):
        TimeWindow(start=start, end=end)


@pytest.mark.parametrize("metric", ["rate(http[5m])", "Upper", "cpu util", "", "x" * 65])
def test_metric_query_accepts_only_catalog_keys(metric: str) -> None:
    with pytest.raises(ValidationError):
        MetricQuery(metric=metric, window=WINDOW)


def test_unsupported_or_error_results_cannot_carry_data() -> None:
    with pytest.raises(ValidationError):
        ConnectorResult(
            status=ResultStatus.UNSUPPORTED,
            capability=Capability.QUERY_METRIC,
            provider="mock",
            source_ref="x",
            retrieved_at=NOW,
            points=(DataPoint(at=NOW, value=1.0),),
        )


def test_mock_preserves_missing_samples_and_reports_no_data() -> None:
    connector = MockConnector(
        metrics={("web-01", "cpu.util"): MetricFixture("percent", (91.0, None, 95.5))},
        alerts={
            "web-01": (
                AlertSummary(
                    external_id="1", title="CPU", severity="high", started_at=NOW
                ),
            )
        },
        resources={"web-01": {"os": "linux"}},
        clock=lambda: NOW,
    )
    metric = connector.query_metric(TARGET, MetricQuery(metric="cpu.util", window=WINDOW))
    assert [point.value for point in metric.points] == [91.0, None, 95.5]
    assert metric.unit == "percent"

    missing = connector.query_metric(TARGET, MetricQuery(metric="mem.used", window=WINDOW))
    assert missing.status is ResultStatus.NO_DATA
    assert missing.points == ()

    assert connector.list_alerts(TARGET, AlertQuery(window=WINDOW)).alerts[0].title == "CPU"
    assert connector.describe_resource(TARGET).attributes == {"os": "linux"}
    other = Target(provider="mock", external_id="other")
    assert connector.describe_resource(other).status is ResultStatus.NO_DATA
    assert connector.list_alerts(other, AlertQuery(window=WINDOW)).status is ResultStatus.NO_DATA
    assert connector.health().status is ResultStatus.OK
    assert connector.query_logs(TARGET, LogQuery(window=WINDOW)).status is ResultStatus.UNSUPPORTED
    assert (Capability.QUERY_METRIC, "web-01") in connector.calls

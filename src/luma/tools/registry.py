"""Closed catalog of tools the investigator may request.

Each tool has a versioned, extra-forbidding argument schema. The model never names a tenant,
provider, host, URL or query string: it names a tool, an internal resource_id and typed arguments.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Self

from pydantic import Field, model_validator

from luma.connectors import (
    Aggregation,
    AlertQuery,
    Capability,
    Connector,
    ConnectorResult,
    LogQuery,
    MetricQuery,
    Target,
    TimeWindow,
)
from luma.connectors.contracts import MAX_ITEMS, DiagnosticKey, LogTemplateKey, MetricKey
from luma.domain.base import AwareDateTime, DomainModel


class ToolArguments(DomainModel):
    def window_span(self) -> timedelta | None:
        return None


class WindowArguments(ToolArguments):
    start: AwareDateTime
    end: AwareDateTime

    @model_validator(mode="after")
    def validate_window(self) -> Self:
        TimeWindow(start=self.start, end=self.end)
        return self

    def window(self) -> TimeWindow:
        return TimeWindow(start=self.start, end=self.end)

    def window_span(self) -> timedelta | None:
        return self.end - self.start


class NoArguments(ToolArguments):
    pass


class QueryMetricArguments(WindowArguments):
    metric: MetricKey
    step_seconds: Annotated[int, Field(ge=10, le=3_600)] = 60
    aggregation: Aggregation = Aggregation.AVG


class ListAlertsArguments(WindowArguments):
    limit: Annotated[int, Field(ge=1, le=MAX_ITEMS)] = 50


class QueryLogsArguments(WindowArguments):
    template: LogTemplateKey = "errors"
    limit: Annotated[int, Field(ge=1, le=MAX_ITEMS)] = 100


class QueryDiagnosticArguments(ToolArguments):
    template: DiagnosticKey


Dispatch = Callable[[Connector, Target, ToolArguments], ConnectorResult]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    version: int
    capability: Capability
    arguments: type[ToolArguments]
    dispatch: Dispatch


def _describe(connector: Connector, target: Target, _: ToolArguments) -> ConnectorResult:
    return connector.describe_resource(target)


def _describe_monitoring(
    connector: Connector, target: Target, _: ToolArguments
) -> ConnectorResult:
    return connector.describe_monitoring(target)


def _query_diagnostic(
    connector: Connector, target: Target, args: ToolArguments
) -> ConnectorResult:
    assert isinstance(args, QueryDiagnosticArguments)
    return connector.query_diagnostic(target, args.template)


def _query_metric(connector: Connector, target: Target, args: ToolArguments) -> ConnectorResult:
    assert isinstance(args, QueryMetricArguments)
    query = MetricQuery(
        metric=args.metric,
        window=args.window(),
        step_seconds=args.step_seconds,
        aggregation=args.aggregation,
    )
    return connector.query_metric(target, query)


def _list_alerts(connector: Connector, target: Target, args: ToolArguments) -> ConnectorResult:
    assert isinstance(args, ListAlertsArguments)
    return connector.list_alerts(target, AlertQuery(window=args.window(), limit=args.limit))


def _query_logs(connector: Connector, target: Target, args: ToolArguments) -> ConnectorResult:
    assert isinstance(args, QueryLogsArguments)
    query = LogQuery(window=args.window(), template=args.template, limit=args.limit)
    return connector.query_logs(target, query)


TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec("describe_resource", 1, Capability.DESCRIBE_RESOURCE, NoArguments, _describe),
        ToolSpec(
            "query_metric", 1, Capability.QUERY_METRIC, QueryMetricArguments, _query_metric
        ),
        ToolSpec("list_alerts", 1, Capability.LIST_ALERTS, ListAlertsArguments, _list_alerts),
        ToolSpec("query_logs", 1, Capability.QUERY_LOGS, QueryLogsArguments, _query_logs),
        ToolSpec(
            "describe_monitoring",
            1,
            Capability.DESCRIBE_MONITORING,
            NoArguments,
            _describe_monitoring,
        ),
        ToolSpec(
            "query_diagnostic",
            1,
            Capability.QUERY_DIAGNOSTIC,
            QueryDiagnosticArguments,
            _query_diagnostic,
        ),
    )
}

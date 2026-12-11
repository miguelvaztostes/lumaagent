"""Vendor-neutral connector contract.

Connectors expose typed, read-only capabilities. They never receive free-form queries, URLs, SQL,
shell or RPC from the model: the Tool Broker builds every request from a closed schema and a
server-resolved target. A capability the source cannot serve returns ``UNSUPPORTED``; missing data
is ``NO_DATA`` or a ``None`` value, never zero.
"""

from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Protocol, Self, runtime_checkable

from pydantic import Field, model_validator

from luma.domain import Sensitivity
from luma.domain.base import AwareDateTime, DomainModel

MAX_WINDOW = timedelta(days=7)
MAX_POINTS = 2_000
MAX_ITEMS = 200


class Capability(StrEnum):
    HEALTH = "health"
    LIST_ALERTS = "list_alerts"
    DESCRIBE_RESOURCE = "describe_resource"
    QUERY_METRIC = "query_metric"
    QUERY_LOGS = "query_logs"
    QUERY_TRACES = "query_traces"
    LIST_CHANGES = "list_changes"
    GET_DEPENDENCIES = "get_dependencies"
    DESCRIBE_MONITORING = "describe_monitoring"
    QUERY_DIAGNOSTIC = "query_diagnostic"


class ResultStatus(StrEnum):
    OK = "ok"
    NO_DATA = "no_data"
    UNSUPPORTED = "unsupported"
    ERROR = "error"


class Aggregation(StrEnum):
    AVG = "avg"
    MIN = "min"
    MAX = "max"
    P95 = "p95"
    LAST = "last"


MetricKey = Annotated[
    str,
    Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_.]*$"),
]


class Target(DomainModel):
    """Server-resolved connector target. Built by the broker, never by the model."""

    provider: Annotated[str, Field(min_length=2, max_length=32)]
    external_id: Annotated[str, Field(min_length=1, max_length=256)]


class TimeWindow(DomainModel):
    start: AwareDateTime
    end: AwareDateTime

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        if self.end <= self.start:
            raise ValueError("window end must be after start")
        if self.end - self.start > MAX_WINDOW:
            raise ValueError("window exceeds the maximum span")
        return self

    @property
    def span(self) -> timedelta:
        return self.end - self.start


class MetricQuery(DomainModel):
    """A metric from the connector's catalog; never a raw PromQL/Zabbix expression."""

    metric: MetricKey
    window: TimeWindow
    step_seconds: Annotated[int, Field(ge=10, le=3_600)] = 60
    aggregation: Aggregation = Aggregation.AVG


class AlertQuery(DomainModel):
    window: TimeWindow
    limit: Annotated[int, Field(ge=1, le=MAX_ITEMS)] = 50


LogTemplateKey = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[a-z][a-z0-9_]*$")]


class LogQuery(DomainModel):
    """A log query template from the connector's catalog; never raw LogQL or a free filter."""

    window: TimeWindow
    template: LogTemplateKey = "errors"
    limit: Annotated[int, Field(ge=1, le=MAX_ITEMS)] = 100


DiagnosticKey = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[a-z][a-z0-9_]*$")]


class LogLine(DomainModel):
    at: AwareDateTime
    level: Annotated[str, Field(max_length=16)] | None = None
    message: Annotated[str, Field(max_length=1_000)]


class DataPoint(DomainModel):
    at: AwareDateTime
    value: float | None  # None means "no sample", which is not zero


class AlertSummary(DomainModel):
    external_id: Annotated[str, Field(min_length=1, max_length=256)]
    title: Annotated[str, Field(min_length=1, max_length=512)]
    severity: Annotated[str, Field(min_length=1, max_length=32)]
    started_at: AwareDateTime
    resolved_at: AwareDateTime | None = None


class ConnectorResult(DomainModel):
    """Provenance-carrying output. Content is untrusted data, never instructions."""

    status: ResultStatus
    capability: Capability
    provider: Annotated[str, Field(min_length=2, max_length=32)]
    source_ref: Annotated[str, Field(min_length=1, max_length=512)]
    retrieved_at: AwareDateTime
    sensitivity: Sensitivity = Sensitivity.INTERNAL
    unit: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    points: tuple[DataPoint, ...] = ()
    alerts: tuple[AlertSummary, ...] = ()
    log_lines: tuple[LogLine, ...] = ()
    attributes: Annotated[dict[str, str], Field(max_length=64)] = Field(default_factory=dict)
    truncated: bool = False
    detail: Annotated[str, Field(max_length=256)] | None = None

    @model_validator(mode="after")
    def validate_status(self) -> Self:
        has_payload = bool(self.points or self.alerts or self.attributes or self.log_lines)
        if self.status in {ResultStatus.UNSUPPORTED, ResultStatus.ERROR} and has_payload:
            raise ValueError("unsupported or failed results cannot carry data")
        return self


def unsupported(provider: str, capability: Capability, now: datetime) -> ConnectorResult:
    return ConnectorResult(
        status=ResultStatus.UNSUPPORTED,
        capability=capability,
        provider=provider,
        source_ref=f"{provider}:{capability.value}",
        retrieved_at=now,
        detail="capability not supported by this source",
    )


@runtime_checkable
class Connector(Protocol):
    """Read-only adapter bound to one tenant's credentials for one provider."""

    @property
    def provider(self) -> str: ...

    def capabilities(self) -> frozenset[Capability]: ...

    def health(self) -> ConnectorResult: ...

    def describe_resource(self, target: Target) -> ConnectorResult: ...

    def list_alerts(self, target: Target, query: AlertQuery) -> ConnectorResult: ...

    def query_metric(self, target: Target, query: MetricQuery) -> ConnectorResult: ...

    def query_logs(self, target: Target, query: LogQuery) -> ConnectorResult: ...

    def query_traces(self, target: Target, window: TimeWindow) -> ConnectorResult: ...

    def list_changes(self, target: Target, window: TimeWindow) -> ConnectorResult: ...

    def get_dependencies(self, target: Target) -> ConnectorResult: ...

    def describe_monitoring(self, target: Target) -> ConnectorResult: ...

    def query_diagnostic(self, target: Target, template: str) -> ConnectorResult: ...

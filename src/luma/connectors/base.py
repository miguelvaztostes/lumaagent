"""Base class: every capability is UNSUPPORTED unless a connector overrides it."""

from collections.abc import Callable
from datetime import UTC, datetime

from luma.connectors.contracts import (
    AlertQuery,
    Capability,
    ConnectorResult,
    LogQuery,
    MetricQuery,
    Target,
    TimeWindow,
    unsupported,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class BaseConnector:
    def __init__(self, provider: str, clock: Callable[[], datetime] = _utc_now) -> None:
        self._provider = provider
        self._clock = clock

    @property
    def provider(self) -> str:
        return self._provider

    def capabilities(self) -> frozenset[Capability]:
        return frozenset()

    def _unsupported(self, capability: Capability) -> ConnectorResult:
        return unsupported(self._provider, capability, self._clock())

    def health(self) -> ConnectorResult:
        return self._unsupported(Capability.HEALTH)

    def describe_resource(self, target: Target) -> ConnectorResult:
        return self._unsupported(Capability.DESCRIBE_RESOURCE)

    def list_alerts(self, target: Target, query: AlertQuery) -> ConnectorResult:
        return self._unsupported(Capability.LIST_ALERTS)

    def query_metric(self, target: Target, query: MetricQuery) -> ConnectorResult:
        return self._unsupported(Capability.QUERY_METRIC)

    def query_logs(self, target: Target, query: LogQuery) -> ConnectorResult:
        return self._unsupported(Capability.QUERY_LOGS)

    def query_traces(self, target: Target, window: TimeWindow) -> ConnectorResult:
        return self._unsupported(Capability.QUERY_TRACES)

    def list_changes(self, target: Target, window: TimeWindow) -> ConnectorResult:
        return self._unsupported(Capability.LIST_CHANGES)

    def get_dependencies(self, target: Target) -> ConnectorResult:
        return self._unsupported(Capability.GET_DEPENDENCIES)

    def describe_monitoring(self, target: Target) -> ConnectorResult:
        return self._unsupported(Capability.DESCRIBE_MONITORING)

    def query_diagnostic(self, target: Target, template: str) -> ConnectorResult:
        return self._unsupported(Capability.QUERY_DIAGNOSTIC)

"""Deterministic in-memory connector for tests, fixtures and offline development."""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from luma.connectors.base import BaseConnector
from luma.connectors.contracts import (
    AlertQuery,
    AlertSummary,
    Capability,
    ConnectorResult,
    DataPoint,
    MetricQuery,
    ResultStatus,
    Target,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class MetricFixture:
    unit: str
    values: tuple[float | None, ...]


@dataclass
class MockConnector(BaseConnector):
    """Serves fixtures keyed by external_id. Records every call for assertions."""

    mock_provider: str = "mock"
    metrics: Mapping[tuple[str, str], MetricFixture] = field(default_factory=dict)
    alerts: Mapping[str, tuple[AlertSummary, ...]] = field(default_factory=dict)
    resources: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    supported: frozenset[Capability] = frozenset(
        {
            Capability.HEALTH,
            Capability.DESCRIBE_RESOURCE,
            Capability.LIST_ALERTS,
            Capability.QUERY_METRIC,
        }
    )
    delay_seconds: float = 0.0
    fail_with: type[Exception] | None = None
    clock: Callable[[], datetime] = _utc_now
    calls: list[tuple[Capability, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        BaseConnector.__init__(self, self.mock_provider, self.clock)

    def capabilities(self) -> frozenset[Capability]:
        return self.supported

    def _enter(self, capability: Capability, target: Target | None) -> ConnectorResult | None:
        self.calls.append((capability, target.external_id if target else ""))
        if capability not in self.supported:
            return self._unsupported(capability)
        if self.delay_seconds:
            time.sleep(self.delay_seconds)
        if self.fail_with is not None:
            raise self.fail_with("simulated connector failure")
        return None

    def _result(self, capability: Capability, ref: str, **values: object) -> ConnectorResult:
        return ConnectorResult(
            capability=capability,
            provider=self.provider,
            source_ref=f"mock://{self.provider}/{ref}",
            retrieved_at=self.clock(),
            **values,  # type: ignore[arg-type]
        )

    def health(self) -> ConnectorResult:
        early = self._enter(Capability.HEALTH, None)
        return early or self._result(Capability.HEALTH, "health", status=ResultStatus.OK)

    def describe_resource(self, target: Target) -> ConnectorResult:
        early = self._enter(Capability.DESCRIBE_RESOURCE, target)
        if early:
            return early
        attributes = self.resources.get(target.external_id)
        if attributes is None:
            return self._result(
                Capability.DESCRIBE_RESOURCE, target.external_id, status=ResultStatus.NO_DATA
            )
        return self._result(
            Capability.DESCRIBE_RESOURCE,
            target.external_id,
            status=ResultStatus.OK,
            attributes=dict(attributes),
        )

    def list_alerts(self, target: Target, query: AlertQuery) -> ConnectorResult:
        early = self._enter(Capability.LIST_ALERTS, target)
        if early:
            return early
        items = tuple(
            alert
            for alert in self.alerts.get(target.external_id, ())
            if query.window.start <= alert.started_at <= query.window.end
        )
        return self._result(
            Capability.LIST_ALERTS,
            f"{target.external_id}/alerts",
            status=ResultStatus.OK if items else ResultStatus.NO_DATA,
            alerts=items[: query.limit],
            truncated=len(items) > query.limit,
        )

    def query_metric(self, target: Target, query: MetricQuery) -> ConnectorResult:
        early = self._enter(Capability.QUERY_METRIC, target)
        if early:
            return early
        fixture = self.metrics.get((target.external_id, query.metric))
        ref = f"{target.external_id}/{query.metric}"
        if fixture is None:
            return self._result(Capability.QUERY_METRIC, ref, status=ResultStatus.NO_DATA)
        step = timedelta(seconds=query.step_seconds)
        points = tuple(
            DataPoint(at=query.window.start + index * step, value=value)
            for index, value in enumerate(fixture.values)
            if query.window.start + index * step <= query.window.end
        )
        return self._result(
            Capability.QUERY_METRIC,
            ref,
            status=ResultStatus.OK if points else ResultStatus.NO_DATA,
            unit=fixture.unit,
            points=points,
        )

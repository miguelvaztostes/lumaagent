"""Read-only Prometheus connector with the same contract as the Zabbix connector."""

import math
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from luma.connectors.base import BaseConnector
from luma.connectors.contracts import (
    MAX_ITEMS,
    MAX_POINTS,
    AlertQuery,
    AlertSummary,
    Capability,
    ConnectorResult,
    MetricQuery,
    ResultStatus,
    Target,
)
from luma.connectors.prometheus.catalog import (
    DEFAULT_METRIC_CATALOG,
    SELECTOR,
    MetricTemplate,
    render,
)
from luma.connectors.prometheus.client import PrometheusClient, PrometheusError
from luma.connectors.series import bucketize

PROVIDER = "prometheus"
SUPPORTED_MAJOR_VERSIONS = frozenset({2, 3})
ALERTS_STEP_SECONDS = 60


def _utc_now() -> datetime:
    return datetime.now(UTC)


def is_supported_version(version: str) -> bool:
    head = version.removeprefix("v").split(".", 1)[0]
    return head.isdigit() and int(head) in SUPPORTED_MAJOR_VERSIONS


def _sample(raw: Any) -> tuple[int, float] | None:
    """Parse a ``[ts, "value"]`` pair. NaN/Inf are not data."""
    clock, text = raw
    value = float(text)
    if not math.isfinite(value):
        return None
    return int(float(clock)), value


class PrometheusConnector(BaseConnector):
    def __init__(
        self,
        client: PrometheusClient,
        *,
        metric_catalog: Mapping[str, MetricTemplate] = DEFAULT_METRIC_CATALOG,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        super().__init__(PROVIDER, clock)
        self._client = client
        self._catalog = dict(metric_catalog)

    def capabilities(self) -> frozenset[Capability]:
        return frozenset(
            {
                Capability.HEALTH,
                Capability.DESCRIBE_RESOURCE,
                Capability.LIST_ALERTS,
                Capability.QUERY_METRIC,
            }
        )

    def _result(self, capability: Capability, ref: str, **values: Any) -> ConnectorResult:
        return ConnectorResult(
            capability=capability,
            provider=PROVIDER,
            source_ref=f"prometheus:{ref}"[:512],
            retrieved_at=self._clock(),
            **values,
        )

    def _error(self, capability: Capability, ref: str, detail: str) -> ConnectorResult:
        return self._result(capability, ref, status=ResultStatus.ERROR, detail=detail[:256])

    def _matrix(self, promql: str, start: datetime, end: datetime, step: int) -> list[Any]:
        data = self._client.get(
            "query_range",
            {
                "query": promql,
                "start": str(int(start.timestamp())),
                "end": str(int(end.timestamp())),
                "step": f"{step}s",
            },
        )
        if not isinstance(data, dict) or data.get("resultType") != "matrix":
            raise ValueError("unexpected result type")
        result = data.get("result")
        if not isinstance(result, list):
            raise ValueError("invalid result")
        return result

    # -- capabilities ----------------------------------------------------------------------

    def health(self) -> ConnectorResult:
        try:
            data = self._client.get("buildinfo")
            version = str(data["version"])
        except PrometheusError as error:
            return self._error(Capability.HEALTH, "buildinfo", str(error))
        except (KeyError, TypeError):
            return self._error(Capability.HEALTH, "buildinfo", "invalid buildinfo")
        if not is_supported_version(version):
            return self._error(Capability.HEALTH, "buildinfo", "unsupported prometheus version")
        return self._result(
            Capability.HEALTH,
            "buildinfo",
            status=ResultStatus.OK,
            attributes={"version": version[:32]},
        )

    def describe_resource(self, target: Target) -> ConnectorResult:
        ref = f"instance/{target.external_id}"
        try:
            data = self._client.get(
                "query", {"query": render(f"up{{{SELECTOR}}}", target.external_id)}
            )
            series = data["result"] if isinstance(data, dict) else None
            if not isinstance(series, list):
                raise ValueError("invalid result")
        except PrometheusError as error:
            return self._error(Capability.DESCRIBE_RESOURCE, ref, str(error))
        except (KeyError, TypeError, ValueError):
            return self._error(Capability.DESCRIBE_RESOURCE, ref, "invalid prometheus data")
        if not series:
            return self._result(Capability.DESCRIBE_RESOURCE, ref, status=ResultStatus.NO_DATA)
        jobs = sorted({str(item.get("metric", {}).get("job", "")) for item in series} - {""})
        up = [str(item.get("value", [None, ""])[1]) for item in series]
        attributes = {
            "instance": target.external_id,
            "jobs": ",".join(jobs)[:256],
            "targets": str(len(series)),
            "targets_up": str(sum(1 for value in up if value == "1")),
        }
        return self._result(
            Capability.DESCRIBE_RESOURCE, ref, status=ResultStatus.OK, attributes=attributes
        )

    def list_alerts(self, target: Target, query: AlertQuery) -> ConnectorResult:
        ref = f"instance/{target.external_id}/alerts"
        step = max(
            ALERTS_STEP_SECONDS,
            math.ceil(query.window.span.total_seconds() / MAX_POINTS),
        )
        try:
            promql = render(f'ALERTS{{alertstate="firing",{SELECTOR}}}', target.external_id)
            series = self._matrix(promql, query.window.start, query.window.end, step)
            alerts: list[AlertSummary] = []
            for item in series:
                labels = item.get("metric", {})
                samples = [s for s in (_sample(v) for v in item.get("values", [])) if s]
                if not samples:
                    continue
                first, last = samples[0][0], samples[-1][0]
                still_firing = last + step >= int(query.window.end.timestamp())
                alerts.append(
                    AlertSummary(
                        external_id=f"{labels.get('alertname', 'unknown')}@{first}"[:256],
                        title=str(labels.get("alertname") or "unnamed alert")[:512],
                        severity=str(labels.get("severity") or "unknown")[:32],
                        started_at=datetime.fromtimestamp(first, tz=UTC),
                        resolved_at=(
                            None if still_firing else datetime.fromtimestamp(last + step, tz=UTC)
                        ),
                    )
                )
        except PrometheusError as error:
            return self._error(Capability.LIST_ALERTS, ref, str(error))
        except (KeyError, TypeError, ValueError):
            return self._error(Capability.LIST_ALERTS, ref, "invalid prometheus data")
        alerts.sort(key=lambda alert: alert.started_at, reverse=True)
        limit = min(query.limit, MAX_ITEMS)
        return self._result(
            Capability.LIST_ALERTS,
            ref,
            status=ResultStatus.OK if alerts else ResultStatus.NO_DATA,
            alerts=tuple(alerts[:limit]),
            truncated=len(alerts) > limit,
        )

    def query_metric(self, target: Target, query: MetricQuery) -> ConnectorResult:
        ref = f"instance/{target.external_id}/{query.metric}"
        template = self._catalog.get(query.metric)
        if template is None:
            return self._result(
                Capability.QUERY_METRIC,
                ref,
                status=ResultStatus.NO_DATA,
                detail="metric not mapped for prometheus",
            )
        span = query.window.span.total_seconds()
        step = max(query.step_seconds, math.ceil(span / MAX_POINTS))
        try:
            series = self._matrix(
                render(template, target.external_id), query.window.start, query.window.end, step
            )
            samples: list[tuple[int, float]] = []
            for item in series:
                for raw in item.get("values", []):
                    parsed = _sample(raw)
                    if parsed is not None:
                        samples.append((parsed[0], parsed[1] * template.scale))
        except PrometheusError as error:
            return self._error(Capability.QUERY_METRIC, ref, str(error))
        except (KeyError, TypeError, ValueError):
            return self._error(Capability.QUERY_METRIC, ref, "invalid prometheus data")

        samples.sort()
        points, truncated = bucketize(
            samples, query.window.start, query.window.end, step, query.aggregation
        )
        has_data = any(point.value is not None for point in points)
        return self._result(
            Capability.QUERY_METRIC,
            ref,
            status=ResultStatus.OK if has_data else ResultStatus.NO_DATA,
            unit=template.unit,
            points=points if has_data else (),
            truncated=truncated,
            attributes={"series": str(len(series)), "step_seconds": str(step)},
        )

"""Read-only Zabbix connector implementing the Luma Connector contract.

Metrics are addressed by Luma catalog keys mapped server-side to Zabbix item keys; the model can
never send an item key, host id or API method. Windows up to ``HISTORY_MAX_WINDOW`` read raw
history; longer windows read hourly trends. Samples are bucketed by ``step_seconds``; an empty
bucket is ``None`` (no data), never zero.
"""

import math
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from luma.connectors.base import BaseConnector
from luma.connectors.contracts import (
    MAX_ITEMS,
    Aggregation,
    AlertQuery,
    AlertSummary,
    Capability,
    ConnectorResult,
    MetricQuery,
    ResultStatus,
    Target,
)
from luma.connectors.series import bucketize
from luma.connectors.zabbix.client import ZabbixClient, ZabbixError

PROVIDER = "zabbix"
SUPPORTED_MAJOR_VERSIONS = frozenset({7, 8})
HISTORY_MAX_WINDOW = timedelta(hours=24)
NUMERIC_VALUE_TYPES = {"0": 0, "3": 3}  # float, unsigned
HISTORY_FETCH_LIMIT = 20_000
MAX_TEMPLATES = 20
MAX_TRIGGERS = 40
SEVERITY = {
    "0": "not_classified",
    "1": "information",
    "2": "warning",
    "3": "average",
    "4": "high",
    "5": "disaster",
}
DEFAULT_METRIC_CATALOG: Mapping[str, str] = {
    "cpu.util": "system.cpu.util",
    "cpu.load1": "system.cpu.load[all,avg1]",
    "mem.util": "vm.memory.utilization",
    "disk.root.used_pct": "vfs.fs.size[/,pused]",
    "net.icmp.loss": "icmppingloss",
    "agent.available": "zabbix[host,agent,available]",
}


def is_supported_version(version: str) -> bool:
    """Zabbix 7.x and 8.x are supported; anything older (or unparseable) fails closed."""
    head = version.split(".", 1)[0]
    return head.isdigit() and int(head) in SUPPORTED_MAJOR_VERSIONS


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _epoch(value: datetime) -> int:
    return int(value.timestamp())


class ZabbixConnector(BaseConnector):
    def __init__(
        self,
        client: ZabbixClient,
        *,
        metric_catalog: Mapping[str, str] = DEFAULT_METRIC_CATALOG,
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
                Capability.DESCRIBE_MONITORING,
            }
        )

    # -- helpers ---------------------------------------------------------------------------

    def _result(self, capability: Capability, ref: str, **values: Any) -> ConnectorResult:
        return ConnectorResult(
            capability=capability,
            provider=PROVIDER,
            source_ref=f"zabbix:{ref}"[:512],
            retrieved_at=self._clock(),
            **values,
        )

    def _error(self, capability: Capability, ref: str, error: ZabbixError) -> ConnectorResult:
        return self._result(capability, ref, status=ResultStatus.ERROR, detail=str(error)[:256])

    def _host(self, target: Target) -> dict[str, Any] | None:
        hosts = self._client.call(
            "host.get",
            {
                "output": ["hostid", "host", "name", "status", "maintenance_status"],
                "filter": {"host": [target.external_id]},
                "limit": 2,
            },
        )
        if not isinstance(hosts, list) or len(hosts) != 1 or not isinstance(hosts[0], dict):
            return None
        return hosts[0]

    # -- capabilities ----------------------------------------------------------------------

    def health(self) -> ConnectorResult:
        try:
            version = self._client.call("apiinfo.version", {})
        except ZabbixError as error:
            return self._error(Capability.HEALTH, "apiinfo.version", error)
        if not is_supported_version(str(version)):
            return self._result(
                Capability.HEALTH,
                "apiinfo.version",
                status=ResultStatus.ERROR,
                detail="unsupported zabbix api version",
            )
        return self._result(
            Capability.HEALTH,
            "apiinfo.version",
            status=ResultStatus.OK,
            attributes={"api_version": str(version)[:32]},
        )

    def describe_resource(self, target: Target) -> ConnectorResult:
        ref = f"host/{target.external_id}"
        try:
            host = self._host(target)
        except ZabbixError as error:
            return self._error(Capability.DESCRIBE_RESOURCE, ref, error)
        if host is None:
            return self._result(Capability.DESCRIBE_RESOURCE, ref, status=ResultStatus.NO_DATA)
        attributes = {
            "hostid": str(host.get("hostid", ""))[:64],
            "host": str(host.get("host", ""))[:256],
            "name": str(host.get("name", ""))[:256],
            "monitored": "yes" if str(host.get("status")) == "0" else "no",
            "in_maintenance": "yes" if str(host.get("maintenance_status")) == "1" else "no",
        }
        return self._result(
            Capability.DESCRIBE_RESOURCE, ref, status=ResultStatus.OK, attributes=attributes
        )

    def describe_monitoring(self, target: Target) -> ConnectorResult:
        """Templates linked to the host and the triggers that watch it, never their expressions.

        Expressions and macros can carry thresholds tied to credentials or internal names, so only
        the trigger name, priority, enabled flag and current state leave the connector.
        """
        ref = f"host/{target.external_id}/monitoring"
        try:
            host = self._host(target)
            if host is None:
                return self._result(
                    Capability.DESCRIBE_MONITORING, ref, status=ResultStatus.NO_DATA
                )
            hostid = str(host.get("hostid", ""))
            templates = self._client.call(
                "template.get",
                {
                    "output": ["templateid", "name", "vendor_name", "vendor_version"],
                    "hostids": [hostid],
                    "limit": MAX_TEMPLATES,
                },
            )
            triggers = self._client.call(
                "trigger.get",
                {
                    "output": ["triggerid", "description", "priority", "status", "value"],
                    "hostids": [hostid],
                    "sortfield": "priority",
                    "sortorder": "DESC",
                    "limit": MAX_TRIGGERS + 1,
                },
            )
        except ZabbixError as error:
            return self._error(Capability.DESCRIBE_MONITORING, ref, error)
        if not isinstance(templates, list) or not isinstance(triggers, list):
            return self._error(
                Capability.DESCRIBE_MONITORING, ref, ZabbixError("invalid monitoring data")
            )
        attributes: dict[str, str] = {}
        official = 0
        for index, template in enumerate(templates[:MAX_TEMPLATES]):
            if not isinstance(template, dict):
                continue
            vendor = str(template.get("vendor_name") or "")[:64]
            is_official = vendor.lower() == "zabbix"
            official += is_official
            label = "oficial" if is_official else ("fornecedor " + vendor if vendor else "local")
            version = str(template.get("vendor_version") or "")[:16]
            name = str(template.get("name", ""))[:160]
            attributes[f"template.{index:02d}"] = " | ".join(
                part for part in (name, label, version) if part
            )
        valid = [trigger for trigger in triggers if isinstance(trigger, dict)]
        truncated = len(valid) > MAX_TRIGGERS
        firing = 0
        for index, trigger in enumerate(valid[:MAX_TRIGGERS]):
            severity = SEVERITY.get(str(trigger.get("priority")), "unknown")
            enabled = "ativo" if str(trigger.get("status")) == "0" else "desativado"
            state = "PROBLEMA" if str(trigger.get("value")) == "1" else "ok"
            firing += state == "PROBLEMA"
            name = str(trigger.get("description", ""))[:200]
            attributes[f"trigger.{index:02d}"] = f"{severity} | {enabled} | {state} | {name}"
        attributes["templates_total"] = str(len(templates))
        attributes["templates_oficiais"] = str(official)
        attributes["triggers_total"] = str(min(len(valid), MAX_TRIGGERS))
        attributes["triggers_em_problema"] = str(firing)
        return self._result(
            Capability.DESCRIBE_MONITORING,
            ref,
            status=ResultStatus.OK,
            attributes=attributes,
            truncated=truncated,
        )

    def list_alerts(self, target: Target, query: AlertQuery) -> ConnectorResult:
        ref = f"host/{target.external_id}/problems"
        try:
            host = self._host(target)
            if host is None:
                return self._result(Capability.LIST_ALERTS, ref, status=ResultStatus.NO_DATA)
            problems = self._client.call(
                "problem.get",
                {
                    "output": ["eventid", "name", "severity", "clock", "r_clock"],
                    "hostids": [str(host["hostid"])],
                    "time_from": _epoch(query.window.start),
                    "time_till": _epoch(query.window.end),
                    "recent": True,
                    "sortfield": ["eventid"],
                    "sortorder": "DESC",
                    "limit": min(query.limit + 1, MAX_ITEMS + 1),
                },
            )
        except ZabbixError as error:
            return self._error(Capability.LIST_ALERTS, ref, error)
        if not isinstance(problems, list):
            return self._error(Capability.LIST_ALERTS, ref, ZabbixError("invalid problem list"))

        alerts: list[AlertSummary] = []
        for problem in problems[: query.limit]:
            try:
                resolved = int(problem.get("r_clock") or 0)
                alerts.append(
                    AlertSummary(
                        external_id=str(problem["eventid"]),
                        title=(str(problem.get("name") or "unnamed problem"))[:512],
                        severity=SEVERITY.get(str(problem.get("severity")), "unknown"),
                        started_at=datetime.fromtimestamp(int(problem["clock"]), tz=UTC),
                        resolved_at=(
                            datetime.fromtimestamp(resolved, tz=UTC) if resolved else None
                        ),
                    )
                )
            except (KeyError, TypeError, ValueError):
                return self._error(
                    Capability.LIST_ALERTS, ref, ZabbixError("invalid problem record")
                )
        return self._result(
            Capability.LIST_ALERTS,
            ref,
            status=ResultStatus.OK if alerts else ResultStatus.NO_DATA,
            alerts=tuple(alerts),
            truncated=len(problems) > query.limit,
        )

    def query_metric(self, target: Target, query: MetricQuery) -> ConnectorResult:
        ref = f"host/{target.external_id}/{query.metric}"
        item_key = self._catalog.get(query.metric)
        if item_key is None:
            # The metric is valid Luma vocabulary but this source has no mapping for it.
            return self._result(
                Capability.QUERY_METRIC,
                ref,
                status=ResultStatus.NO_DATA,
                detail="metric not mapped for zabbix",
            )
        try:
            host = self._host(target)
            if host is None:
                return self._result(Capability.QUERY_METRIC, ref, status=ResultStatus.NO_DATA)
            items = self._client.call(
                "item.get",
                {
                    "output": ["itemid", "value_type", "units"],
                    "hostids": [str(host["hostid"])],
                    "filter": {"key_": [item_key]},
                    "limit": 2,
                },
            )
            if not isinstance(items, list) or len(items) != 1:
                return self._result(Capability.QUERY_METRIC, ref, status=ResultStatus.NO_DATA)
            item = items[0]
            value_type = NUMERIC_VALUE_TYPES.get(str(item.get("value_type")))
            if value_type is None:
                return self._result(
                    Capability.QUERY_METRIC,
                    ref,
                    status=ResultStatus.NO_DATA,
                    detail="item is not numeric",
                )
            samples = self._samples(str(item["itemid"]), value_type, query)
        except ZabbixError as error:
            return self._error(Capability.QUERY_METRIC, ref, error)
        except (KeyError, TypeError, ValueError):
            return self._error(Capability.QUERY_METRIC, ref, ZabbixError("invalid item data"))

        points, truncated = bucketize(
            samples, query.window.start, query.window.end, query.step_seconds, query.aggregation
        )
        has_data = any(point.value is not None for point in points)
        units = str(item.get("units") or "").strip()[:64] or None
        return self._result(
            Capability.QUERY_METRIC,
            ref,
            status=ResultStatus.OK if has_data else ResultStatus.NO_DATA,
            unit=units,
            points=points if has_data else (),
            truncated=truncated,
            attributes={"source": "history" if self._use_history(query) else "trend"},
        )

    def _use_history(self, query: MetricQuery) -> bool:
        return query.window.span <= HISTORY_MAX_WINDOW

    def _samples(self, itemid: str, value_type: int, query: MetricQuery) -> list[tuple[int, float]]:
        window = {
            "itemids": [itemid],
            "time_from": _epoch(query.window.start),
            "time_till": _epoch(query.window.end),
        }
        if self._use_history(query):
            rows = self._client.call(
                "history.get",
                {
                    **window,
                    "output": ["clock", "value"],
                    "history": value_type,
                    "sortfield": "clock",
                    "sortorder": "ASC",
                    "limit": HISTORY_FETCH_LIMIT,
                },
            )
            field = "value"
        else:
            rows = self._client.call(
                "trend.get",
                {**window, "output": ["clock", "value_avg", "value_min", "value_max"]},
            )
            field = {
                Aggregation.MIN: "value_min",
                Aggregation.MAX: "value_max",
            }.get(query.aggregation, "value_avg")
        if not isinstance(rows, list):
            raise ValueError("invalid sample list")
        samples: list[tuple[int, float]] = []
        for row in rows:
            value = float(row[field])
            if math.isfinite(value):
                samples.append((int(row["clock"]), value))
        return samples

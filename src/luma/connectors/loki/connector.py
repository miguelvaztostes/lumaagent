"""Read-only Loki connector: health, describe_resource and query_logs from fixed templates."""

import unicodedata
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from luma.connectors.base import BaseConnector
from luma.connectors.contracts import (
    Capability,
    ConnectorResult,
    LogLine,
    LogQuery,
    ResultStatus,
    Target,
)
from luma.connectors.loki.catalog import (
    DEFAULT_LOG_CATALOG,
    DEFAULT_TARGET_LABEL,
    SELECTOR,
    render,
    selector_for,
)
from luma.connectors.loki.client import LokiClient, LokiError

PROVIDER = "loki"
SUPPORTED_MAJOR_VERSIONS = frozenset({2, 3})
DESCRIBE_LOOKBACK = timedelta(hours=1)
LEVEL_LABELS = ("level", "detected_level", "severity", "lvl")
MAX_MESSAGE = 1_000


def _utc_now() -> datetime:
    return datetime.now(UTC)


def is_supported_version(version: str) -> bool:
    head = version.removeprefix("v").split(".", 1)[0]
    return head.isdigit() and int(head) in SUPPORTED_MAJOR_VERSIONS


def _ns(moment: datetime) -> str:
    return str(int(moment.timestamp()) * 1_000_000_000)


def clean_message(raw: str) -> str:
    """Drop control characters and collapse whitespace; logs are untrusted text."""
    text = "".join(
        " " if unicodedata.category(char).startswith("C") else char for char in raw[:4_000]
    )
    return " ".join(text.split())[:MAX_MESSAGE]


class LokiConnector(BaseConnector):
    def __init__(
        self,
        client: LokiClient,
        *,
        target_label: str = DEFAULT_TARGET_LABEL,
        log_catalog: Mapping[str, str] = DEFAULT_LOG_CATALOG,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        super().__init__(PROVIDER, clock)
        selector_for("probe", target_label)  # validates the label once, at construction
        for template in log_catalog.values():
            render(template, "probe", target_label)
        self._client = client
        self._label = target_label
        self._catalog = dict(log_catalog)

    def capabilities(self) -> frozenset[Capability]:
        return frozenset({Capability.HEALTH, Capability.DESCRIBE_RESOURCE, Capability.QUERY_LOGS})

    def _result(self, capability: Capability, ref: str, **values: Any) -> ConnectorResult:
        return ConnectorResult(
            capability=capability,
            provider=PROVIDER,
            source_ref=f"loki:{ref}"[:512],
            retrieved_at=self._clock(),
            **values,
        )

    def _error(self, capability: Capability, ref: str, detail: str) -> ConnectorResult:
        return self._result(capability, ref, status=ResultStatus.ERROR, detail=detail[:256])

    def health(self) -> ConnectorResult:
        try:
            version = str(self._client.get("buildinfo")["version"])
        except LokiError as error:
            return self._error(Capability.HEALTH, "buildinfo", str(error))
        except (KeyError, TypeError):
            return self._error(Capability.HEALTH, "buildinfo", "invalid buildinfo")
        if not is_supported_version(version):
            return self._error(Capability.HEALTH, "buildinfo", "unsupported loki version")
        return self._result(
            Capability.HEALTH,
            "buildinfo",
            status=ResultStatus.OK,
            attributes={"version": version[:32]},
        )

    def describe_resource(self, target: Target) -> ConnectorResult:
        ref = f"{self._label}/{target.external_id}"
        end = self._clock()
        try:
            data = self._client.get(
                "series",
                {
                    "match[]": render(f"{{{SELECTOR}}}", target.external_id, self._label),
                    "start": _ns(end - DESCRIBE_LOOKBACK),
                    "end": _ns(end),
                },
            )
            if not isinstance(data, list):
                raise ValueError("invalid series")
            streams = [item for item in data if isinstance(item, dict)]
        except LokiError as error:
            return self._error(Capability.DESCRIBE_RESOURCE, ref, str(error))
        except ValueError:
            return self._error(Capability.DESCRIBE_RESOURCE, ref, "invalid loki data")
        if not streams:
            return self._result(Capability.DESCRIBE_RESOURCE, ref, status=ResultStatus.NO_DATA)
        jobs = sorted({str(item.get("job", "")) for item in streams} - {""})
        labels = sorted({str(key) for item in streams for key in item})
        return self._result(
            Capability.DESCRIBE_RESOURCE,
            ref,
            status=ResultStatus.OK,
            attributes={
                self._label: target.external_id,
                "streams": str(len(streams)),
                "jobs": ",".join(jobs)[:256],
                "labels": ",".join(labels)[:256],
            },
        )

    def query_logs(self, target: Target, query: LogQuery) -> ConnectorResult:
        ref = f"{self._label}/{target.external_id}/logs/{query.template}"
        template = self._catalog.get(query.template)
        if template is None:
            return self._result(
                Capability.QUERY_LOGS,
                ref,
                status=ResultStatus.UNSUPPORTED,
                detail="log template is not in the catalog",
            )
        try:
            data = self._client.get(
                "query_range",
                {
                    "query": render(template, target.external_id, self._label),
                    "start": _ns(query.window.start),
                    "end": _ns(query.window.end),
                    "limit": str(query.limit),
                    "direction": "backward",
                },
            )
            if not isinstance(data, dict) or data.get("resultType") != "streams":
                raise ValueError("unexpected result type")
            lines = self._lines(data.get("result"), query)
        except LokiError as error:
            return self._error(Capability.QUERY_LOGS, ref, str(error))
        except (AttributeError, KeyError, TypeError, ValueError):
            return self._error(Capability.QUERY_LOGS, ref, "invalid loki data")
        truncated = len(lines) >= query.limit
        lines = sorted(lines, key=lambda line: line.at)[-query.limit :]
        return self._result(
            Capability.QUERY_LOGS,
            ref,
            status=ResultStatus.OK if lines else ResultStatus.NO_DATA,
            log_lines=tuple(lines),
            truncated=truncated,
            attributes={"template": query.template, "lines": str(len(lines))},
        )

    def _lines(self, result: Any, query: LogQuery) -> list[LogLine]:
        if not isinstance(result, list):
            raise ValueError("invalid result")
        start, end = query.window.start, query.window.end
        lines: list[LogLine] = []
        for stream in result:
            labels = stream.get("stream") or {}
            level = next((str(labels[key]) for key in LEVEL_LABELS if key in labels), None)
            for value in stream.get("values", []):
                at = datetime.fromtimestamp(int(value[0]) / 1_000_000_000, tz=UTC)
                if not start <= at <= end:
                    continue
                message = clean_message(str(value[1]))
                if not message:
                    continue
                lines.append(LogLine(at=at, level=level[:16] if level else None, message=message))
        return lines

"""Read-only capability adapters for observability and operational systems."""

from luma.connectors.base import BaseConnector
from luma.connectors.contracts import (
    MAX_ITEMS,
    MAX_POINTS,
    MAX_WINDOW,
    Aggregation,
    AlertQuery,
    AlertSummary,
    Capability,
    Connector,
    ConnectorResult,
    DataPoint,
    LogLine,
    LogQuery,
    LogTemplateKey,
    MetricQuery,
    ResultStatus,
    Target,
    TimeWindow,
    unsupported,
)
from luma.connectors.mock import MetricFixture, MockConnector

__all__ = [
    "MAX_ITEMS",
    "MAX_POINTS",
    "MAX_WINDOW",
    "Aggregation",
    "AlertQuery",
    "AlertSummary",
    "BaseConnector",
    "Capability",
    "Connector",
    "ConnectorResult",
    "DataPoint",
    "LogLine",
    "LogQuery",
    "LogTemplateKey",
    "MetricFixture",
    "MetricQuery",
    "MockConnector",
    "ResultStatus",
    "Target",
    "TimeWindow",
    "unsupported",
]

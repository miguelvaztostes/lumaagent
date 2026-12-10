"""Read-only Loki adapter (direct or via Grafana datasource proxy, LogQL templates)."""

from luma.connectors.loki.catalog import DEFAULT_LOG_CATALOG, render, selector_for
from luma.connectors.loki.client import ENDPOINTS, LokiClient, LokiError
from luma.connectors.loki.connector import (
    SUPPORTED_MAJOR_VERSIONS,
    LokiConnector,
    clean_message,
    is_supported_version,
)
from luma.connectors.loki.settings import LokiConnection, build_loki_connector

__all__ = [
    "DEFAULT_LOG_CATALOG",
    "ENDPOINTS",
    "SUPPORTED_MAJOR_VERSIONS",
    "LokiClient",
    "LokiConnection",
    "LokiConnector",
    "LokiError",
    "build_loki_connector",
    "clean_message",
    "is_supported_version",
    "render",
    "selector_for",
]

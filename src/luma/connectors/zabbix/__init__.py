"""Read-only Zabbix adapter (JSON-RPC)."""

from luma.connectors.series import bucketize
from luma.connectors.zabbix.client import ALLOWED_METHODS, ZabbixClient, ZabbixError
from luma.connectors.zabbix.connector import (
    DEFAULT_METRIC_CATALOG,
    SUPPORTED_MAJOR_VERSIONS,
    ZabbixConnector,
    is_supported_version,
)
from luma.connectors.zabbix.settings import (
    ZabbixConnection,
    build_zabbix_connector,
    env_token_resolver,
)

__all__ = [
    "ALLOWED_METHODS",
    "DEFAULT_METRIC_CATALOG",
    "SUPPORTED_MAJOR_VERSIONS",
    "ZabbixClient",
    "ZabbixConnection",
    "ZabbixConnector",
    "ZabbixError",
    "bucketize",
    "build_zabbix_connector",
    "env_token_resolver",
    "is_supported_version",
]

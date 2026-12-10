"""Per-tenant Zabbix connection settings.

Each SaaS tenant brings its own Zabbix URL and API token. The token is never stored in these
settings: only a reference that the server resolves at connector construction time.
"""

import os
from collections.abc import Callable, Mapping
from typing import Annotated
from uuid import UUID

from pydantic import Field, SecretStr

from luma.connectors.zabbix.client import DEFAULT_TIMEOUT_SECONDS, ZabbixClient
from luma.connectors.zabbix.connector import DEFAULT_METRIC_CATALOG, ZabbixConnector
from luma.domain.base import DomainModel

TOKEN_REF_PREFIX = "env:"
TOKEN_ENV_PREFIX = "LUMA_CONNECTOR_SECRET_"
MIN_TOKEN_LENGTH = 16

TokenResolver = Callable[[str], str | None]


class ZabbixConnection(DomainModel):
    tenant_id: UUID
    url: Annotated[str, Field(min_length=10, max_length=2_048)]
    token_ref: Annotated[
        str,
        Field(pattern=r"^env:LUMA_CONNECTOR_SECRET_[A-Z0-9_]{1,64}$"),
    ]
    timeout_seconds: Annotated[float, Field(gt=0, le=30)] = DEFAULT_TIMEOUT_SECONDS
    allow_insecure_http: bool = False
    metric_catalog: Annotated[
        dict[
            Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.]*$", max_length=64)],
            Annotated[str, Field(min_length=1, max_length=255)],
        ],
        Field(max_length=200),
    ] = Field(default_factory=lambda: dict(DEFAULT_METRIC_CATALOG))


def env_token_resolver(environ: Mapping[str, str] | None = None) -> TokenResolver:
    source = os.environ if environ is None else environ

    def resolve(token_ref: str) -> str | None:
        name = token_ref.removeprefix(TOKEN_REF_PREFIX)
        if not token_ref.startswith(TOKEN_REF_PREFIX) or not name.startswith(TOKEN_ENV_PREFIX):
            return None
        value = source.get(name)
        if value is None or len(value) < MIN_TOKEN_LENGTH:
            return None
        return value

    return resolve


def build_zabbix_connector(
    connection: ZabbixConnection,
    resolve_token: TokenResolver,
    **client_kwargs: object,
) -> ZabbixConnector:
    """Fail closed if the tenant's token cannot be resolved."""
    token = resolve_token(connection.token_ref)
    if token is None:
        raise ValueError("zabbix token is not configured for this tenant")
    client = ZabbixClient(
        connection.url,
        SecretStr(token),
        timeout_seconds=connection.timeout_seconds,
        allow_insecure_http=connection.allow_insecure_http,
        **client_kwargs,  # type: ignore[arg-type]
    )
    return ZabbixConnector(client, metric_catalog=connection.metric_catalog)

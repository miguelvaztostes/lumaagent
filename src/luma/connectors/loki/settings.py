"""Per-tenant Loki connection settings (token and org id resolved server-side)."""

from typing import Annotated
from uuid import UUID

from pydantic import Field, SecretStr

from luma.connectors.loki.catalog import DEFAULT_TARGET_LABEL
from luma.connectors.loki.client import DEFAULT_TIMEOUT_SECONDS, LokiClient
from luma.connectors.loki.connector import LokiConnector
from luma.connectors.zabbix.settings import TokenResolver
from luma.domain.base import DomainModel


class LokiConnection(DomainModel):
    tenant_id: UUID
    url: Annotated[str, Field(min_length=10, max_length=2_048)]
    token_ref: (
        Annotated[str, Field(pattern=r"^env:LUMA_CONNECTOR_SECRET_[A-Z0-9_]{1,64}$")] | None
    ) = None
    org_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.\-]{1,128}$")] | None = None
    target_label: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")] = (
        DEFAULT_TARGET_LABEL
    )
    timeout_seconds: Annotated[float, Field(gt=0, le=30)] = DEFAULT_TIMEOUT_SECONDS
    allow_insecure_http: bool = False


def build_loki_connector(
    connection: LokiConnection,
    resolve_token: TokenResolver,
    **client_kwargs: object,
) -> LokiConnector:
    token: SecretStr | None = None
    if connection.token_ref is not None:
        value = resolve_token(connection.token_ref)
        if value is None:
            raise ValueError("loki token is not configured for this tenant")
        token = SecretStr(value)
    client = LokiClient(
        connection.url,
        token,
        org_id=connection.org_id,
        timeout_seconds=connection.timeout_seconds,
        allow_insecure_http=connection.allow_insecure_http,
        **client_kwargs,  # type: ignore[arg-type]
    )
    return LokiConnector(client, target_label=connection.target_label)

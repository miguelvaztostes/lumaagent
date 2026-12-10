"""Per-tenant Prometheus connection settings (token optional, resolved server-side)."""

from typing import Annotated
from uuid import UUID

from pydantic import Field, SecretStr

from luma.connectors.prometheus.client import DEFAULT_TIMEOUT_SECONDS, PrometheusClient
from luma.connectors.prometheus.connector import PrometheusConnector
from luma.connectors.zabbix.settings import TokenResolver
from luma.domain.base import DomainModel


class PrometheusConnection(DomainModel):
    tenant_id: UUID
    url: Annotated[str, Field(min_length=10, max_length=2_048)]
    token_ref: (
        Annotated[
            str,
            Field(pattern=r"^env:LUMA_CONNECTOR_SECRET_[A-Z0-9_]{1,64}$"),
        ]
        | None
    ) = None
    timeout_seconds: Annotated[float, Field(gt=0, le=30)] = DEFAULT_TIMEOUT_SECONDS
    allow_insecure_http: bool = False


def build_prometheus_connector(
    connection: PrometheusConnection,
    resolve_token: TokenResolver,
    **client_kwargs: object,
) -> PrometheusConnector:
    token: SecretStr | None = None
    if connection.token_ref is not None:
        value = resolve_token(connection.token_ref)
        if value is None:
            raise ValueError("prometheus token is not configured for this tenant")
        token = SecretStr(value)
    client = PrometheusClient(
        connection.url,
        token,
        timeout_seconds=connection.timeout_seconds,
        allow_insecure_http=connection.allow_insecure_http,
        **client_kwargs,  # type: ignore[arg-type]
    )
    return PrometheusConnector(client)

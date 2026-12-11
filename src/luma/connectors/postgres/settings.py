"""Per-tenant PostgreSQL diagnostic connection (password resolved server-side)."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, SecretStr

from luma.connectors.postgres.client import DEFAULT_TIMEOUT_SECONDS, PostgresClient
from luma.connectors.postgres.connector import PostgresConnector
from luma.connectors.zabbix.settings import TokenResolver
from luma.domain.base import DomainModel


class PostgresConnection(DomainModel):
    tenant_id: UUID
    host: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,252}$")]
    port: Annotated[int, Field(ge=1, le=65_535)] = 5432
    user: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_\-]{0,62}$")]
    password_ref: (
        Annotated[str, Field(pattern=r"^env:LUMA_CONNECTOR_SECRET_[A-Z0-9_]{1,64}$")] | None
    ) = None
    health_database: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_\-]{0,62}$")] = "postgres"
    sslmode: Literal["require", "verify-ca", "verify-full", "disable"] = "require"
    timeout_seconds: Annotated[int, Field(ge=1, le=15)] = DEFAULT_TIMEOUT_SECONDS
    allow_insecure_tls: bool = False

    def model_post_init(self, __context: object) -> None:
        if self.sslmode == "disable" and not self.allow_insecure_tls:
            raise ValueError("sslmode=disable needs allow_insecure_tls (lab only)")


def build_postgres_connector(
    connection: PostgresConnection, resolve_token: TokenResolver, **client_kwargs: object
) -> PostgresConnector:
    password: SecretStr | None = None
    if connection.password_ref is not None:
        value = resolve_token(connection.password_ref)
        if value is None:
            raise ValueError("postgres password is not configured for this tenant")
        password = SecretStr(value)
    client = PostgresClient(
        host=connection.host,
        port=connection.port,
        user=connection.user,
        password=password,
        sslmode=connection.sslmode,
        timeout_seconds=connection.timeout_seconds,
        health_database=connection.health_database,
        **client_kwargs,  # type: ignore[arg-type]
    )
    return PostgresConnector(client)

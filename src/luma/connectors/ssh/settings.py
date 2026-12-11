"""Per-tenant SSH probe settings: pinned host keys in the file, private key resolved server-side."""

from typing import Annotated
from uuid import UUID

from pydantic import Field, SecretStr

from luma.connectors.ssh.client import DEFAULT_TIMEOUT_SECONDS, SshProbeClient
from luma.connectors.ssh.connector import SshConnector
from luma.connectors.zabbix.settings import TokenResolver
from luma.domain.base import DomainModel

HostName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,252}$")]
PinnedKey = Annotated[str, Field(min_length=40, max_length=1_100)]


class SshConnection(DomainModel):
    tenant_id: UUID
    user: Annotated[str, Field(pattern=r"^[a-z_][a-z0-9_\-]{0,31}$")] = "luma-probe"
    port: Annotated[int, Field(ge=1, le=65_535)] = 22
    private_key_ref: Annotated[str, Field(pattern=r"^env:LUMA_CONNECTOR_SECRET_[A-Z0-9_]{1,64}$")]
    host_keys: Annotated[dict[HostName, PinnedKey], Field(min_length=1, max_length=500)]
    timeout_seconds: Annotated[float, Field(gt=0, le=20)] = DEFAULT_TIMEOUT_SECONDS


def build_ssh_connector(connection: SshConnection, resolve_token: TokenResolver) -> SshConnector:
    value = resolve_token(connection.private_key_ref)
    if value is None:
        raise ValueError("ssh private key is not configured for this tenant")
    client = SshProbeClient(
        user=connection.user,
        private_key=SecretStr(value.replace("\\n", "\n")),
        host_keys=connection.host_keys,
        port=connection.port,
        timeout_seconds=connection.timeout_seconds,
    )
    return SshConnector(client)

"""Server side of the Diagnostic Gateway.

Gateways, their targets, endpoints, keys and allowed checks come from server-side registration
per tenant. The caller (investigator or API) only names a registered target and an approved check.
"""

import secrets
import socket
import ssl
import struct
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Protocol
from uuid import UUID, uuid4

from pydantic import Field, ValidationError

from luma.domain.base import DomainModel
from luma.gateway.checks import DEFAULT_CHECKS
from luma.gateway.protocol import (
    MAX_ENVELOPE_BYTES,
    CheckRequest,
    CheckResponse,
    Identifier,
    open_sealed,
    seal,
)

REQUEST_TTL = timedelta(seconds=30)


class GatewayDenied(PermissionError):
    pass


class GatewayProtocolError(RuntimeError):
    pass


class GatewayRegistration(DomainModel):
    tenant_id: UUID
    gateway_id: Identifier
    targets: Annotated[frozenset[Identifier], Field(min_length=1, max_length=256)]
    allowed_checks: Annotated[frozenset[str], Field(min_length=1, max_length=64)]
    key_ref: Annotated[str, Field(pattern=r"^env:LUMA_GATEWAY_SECRET_[A-Z0-9_]{1,64}$")]
    host: Annotated[str, Field(min_length=1, max_length=253)]
    port: Annotated[int, Field(ge=1, le=65_535)] = 8_443


class Transport(Protocol):
    def send(self, registration: GatewayRegistration, data: bytes) -> bytes: ...


class RegistrationStore(Protocol):
    def get(self, tenant_id: UUID, gateway_id: str) -> GatewayRegistration | None: ...


KeyResolver = Callable[[str], bytes | None]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class GatewayClient:
    def __init__(
        self,
        registrations: RegistrationStore,
        resolve_key: KeyResolver,
        transport: Transport,
        *,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._registrations = registrations
        self._resolve_key = resolve_key
        self._transport = transport
        self._clock = clock

    def run(
        self,
        tenant_id: UUID,
        gateway_id: str,
        target: str,
        check: str,
        params: Mapping[str, str | int] | None = None,
    ) -> CheckResponse:
        registration = self._registrations.get(tenant_id, gateway_id)
        # Same answer for "absent", "other tenant's" and "not this target".
        if registration is None or registration.tenant_id != tenant_id:
            raise GatewayDenied("gateway not available for this tenant")
        if target not in registration.targets:
            raise GatewayDenied("gateway not available for this tenant")
        spec = DEFAULT_CHECKS.get(check)
        if spec is None or check not in registration.allowed_checks:
            raise GatewayDenied("check not allowed")
        key = self._resolve_key(registration.key_ref)
        if key is None or len(key) < 32:
            raise GatewayDenied("gateway key is not configured")

        now = self._clock()
        request = CheckRequest(
            request_id=uuid4(),
            tenant_id=tenant_id,
            gateway_id=gateway_id,
            target=target,
            check=check,
            check_version=spec.version,
            params=dict(params or {}),
            issued_at=now,
            expires_at=now + REQUEST_TTL,
            nonce=secrets.token_urlsafe(24),
        )
        raw = self._transport.send(registration, seal(request, key))
        payload = open_sealed(raw, key)
        if payload is None:
            raise GatewayProtocolError("gateway response failed verification")
        try:
            response = CheckResponse.model_validate(payload, strict=False)
        except ValidationError:
            raise GatewayProtocolError("gateway response is malformed") from None
        if (
            response.request_id != request.request_id
            or response.gateway_id != gateway_id
            or response.target != target
            or response.check != check
        ):
            raise GatewayProtocolError("gateway response does not match the request")
        return response


class InProcessTransport:
    """For tests and the local fixture: routes envelopes to agents by gateway id."""

    def __init__(self, agents: Mapping[str, Any]) -> None:
        self._agents = agents

    def send(self, registration: GatewayRegistration, data: bytes) -> bytes:
        agent = self._agents.get(registration.gateway_id)
        if agent is None:
            raise GatewayProtocolError("gateway unreachable")
        result: bytes = agent.handle(data)
        return result


def _read_frame(conn: ssl.SSLSocket) -> bytes:
    header = _read_exact(conn, 4)
    (size,) = struct.unpack("!I", header)
    if size > MAX_ENVELOPE_BYTES:
        raise GatewayProtocolError("frame too large")
    return _read_exact(conn, size)


def _read_exact(conn: ssl.SSLSocket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = conn.recv(size - len(data))
        if not chunk:
            raise GatewayProtocolError("connection closed")
        data += chunk
    return data


def write_frame(conn: ssl.SSLSocket, data: bytes) -> None:
    conn.sendall(struct.pack("!I", len(data)) + data)


def read_frame(conn: ssl.SSLSocket) -> bytes:
    return _read_frame(conn)


class TlsSocketTransport:
    """Length-prefixed frames over mutually authenticated TLS 1.3."""

    def __init__(self, context: ssl.SSLContext, *, timeout_seconds: float = 10.0) -> None:
        if context.verify_mode is not ssl.CERT_REQUIRED or not context.check_hostname:
            raise ValueError("client context must verify the gateway certificate and hostname")
        self._context = context
        self._timeout = timeout_seconds

    def send(self, registration: GatewayRegistration, data: bytes) -> bytes:
        try:
            with (
                socket.create_connection(
                    (registration.host, registration.port), timeout=self._timeout
                ) as raw,
                self._context.wrap_socket(raw, server_hostname=registration.host) as conn,
            ):
                write_frame(conn, data)
                return _read_frame(conn)
        except (OSError, ssl.SSLError) as error:
            raise GatewayProtocolError("gateway unreachable or TLS failed") from error

"""Diagnostic Gateway wire protocol.

Every request travels over mutually authenticated TLS *and* carries an HMAC-SHA256 signature
over its canonical JSON, a short expiry and a single-use nonce. The gateway only runs checks from
its own registry, against its own target, with closed parameters. There is no field for a
command, a path, a URL or a host chosen by the caller.
"""

import hashlib
import hmac
import json
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID

from pydantic import Field

from luma.domain.base import AwareDateTime, DomainModel

PROTOCOL_VERSION = 1
MAX_TTL_SECONDS = 60
MAX_ENVELOPE_BYTES = 16_384

CheckName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,47}$")]
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")]


class CheckStatus(StrEnum):
    OK = "ok"
    DENIED = "denied"
    TIMEOUT = "timeout"
    ERROR = "error"


class DenyCode(StrEnum):
    BAD_SIGNATURE = "bad_signature"
    MALFORMED = "malformed"
    WRONG_GATEWAY = "wrong_gateway"
    WRONG_TARGET = "wrong_target"
    EXPIRED = "expired"
    REPLAY = "replay"
    UNKNOWN_CHECK = "unknown_check"
    VERSION_MISMATCH = "version_mismatch"
    INVALID_PARAMS = "invalid_params"
    RATE_LIMITED = "rate_limited"


class CheckRequest(DomainModel):
    protocol: Annotated[int, Field(ge=1, le=1)] = PROTOCOL_VERSION
    request_id: UUID
    tenant_id: UUID
    gateway_id: Identifier
    target: Identifier
    check: CheckName
    check_version: Annotated[int, Field(ge=1, le=1_000)]
    params: Annotated[dict[str, str | int], Field(max_length=8)] = Field(default_factory=dict)
    issued_at: AwareDateTime
    expires_at: AwareDateTime
    nonce: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{16,64}$")]


class CheckResponse(DomainModel):
    protocol: Annotated[int, Field(ge=1, le=1)] = PROTOCOL_VERSION
    request_id: UUID
    gateway_id: Identifier
    target: Identifier
    check: CheckName
    status: CheckStatus
    deny_code: DenyCode | None = None
    output: dict[str, Any] = Field(default_factory=dict)
    truncated: bool = False
    duration_ms: Annotated[int, Field(ge=0)] = 0
    completed_at: AwareDateTime


def canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()


def sign(payload: dict[str, Any], key: bytes) -> str:
    return hmac.new(key, canonical(payload), hashlib.sha256).hexdigest()


def seal(message: CheckRequest | CheckResponse, key: bytes) -> bytes:
    payload = message.model_dump(mode="json")
    return canonical({"payload": payload, "signature": sign(payload, key)})


def open_sealed(raw: bytes, key: bytes) -> dict[str, Any] | None:
    """Return the verified payload, or None for anything malformed or not signed by ``key``."""
    if len(raw) > MAX_ENVELOPE_BYTES:
        return None
    try:
        envelope = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(envelope, dict) or set(envelope) != {"payload", "signature"}:
        return None
    payload, signature = envelope["payload"], envelope["signature"]
    if not isinstance(payload, dict) or not isinstance(signature, str):
        return None
    if not hmac.compare_digest(sign(payload, key), signature):
        return None
    return payload


def ttl_ok(issued_at: datetime, expires_at: datetime, now: datetime, skew_seconds: int) -> bool:
    lifetime = (expires_at - issued_at).total_seconds()
    return (
        0 < lifetime <= MAX_TTL_SECONDS
        and (issued_at - now).total_seconds() <= skew_seconds
        and now < expires_at
    )

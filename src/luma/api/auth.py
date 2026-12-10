"""Bearer-token authentication for the workspace API.

Tokens are resolved server-side to a principal (tenant, subject, roles). Only SHA-256 digests of
tokens are configured, never the tokens themselves. The tenant never comes from the request.
This registry is the lab/pilot mechanism; an OIDC verifier can replace it behind the same
``Authenticator`` protocol.
"""

import hashlib
import hmac
import json
import os
from collections.abc import Iterable
from typing import Annotated, Protocol
from uuid import UUID

from pydantic import Field

from luma.domain.base import DomainModel
from luma.workspace import Principal, Role

MIN_TOKEN_LENGTH = 32
MAX_TOKEN_LENGTH = 512


class TokenGrant(DomainModel):
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    tenant_id: UUID
    subject: Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.@:\-]+$")]
    roles: frozenset[Role] = Field(min_length=1)


class Authenticator(Protocol):
    def authenticate(self, token: str) -> Principal | None: ...


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class TokenRegistry:
    def __init__(self, grants: Iterable[TokenGrant]) -> None:
        self._grants = tuple(grants)

    def authenticate(self, token: str) -> Principal | None:
        if not MIN_TOKEN_LENGTH <= len(token) <= MAX_TOKEN_LENGTH or not token.isprintable():
            return None
        digest = token_digest(token)
        match: TokenGrant | None = None
        for grant in self._grants:  # compare against every grant: constant work per request
            if hmac.compare_digest(grant.sha256, digest):
                match = grant
        if match is None:
            return None
        return Principal(tenant_id=match.tenant_id, subject=match.subject, roles=match.roles)

    @classmethod
    def from_environment(cls, variable: str = "LUMA_API_TOKENS") -> "TokenRegistry | None":
        raw = os.getenv(variable)
        if not raw:
            return None
        data = json.loads(raw)
        if not isinstance(data, list):
            raise ValueError(f"{variable} must be a JSON list")
        return cls(TokenGrant.model_validate(item, strict=False) for item in data)

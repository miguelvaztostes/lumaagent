"""Server-side resolution of webhook signing secrets.

Only a reference (``env:LUMA_INGEST_SECRET_*``) is stored in the database. The secret value never
reaches the model, logs, traces or responses.
"""

import os
from collections.abc import Mapping
from typing import Protocol

ENV_PREFIX = "env:"
ALLOWED_ENV_PREFIX = "LUMA_INGEST_SECRET_"
MIN_SECRET_BYTES = 32


class SecretResolver(Protocol):
    def resolve(self, secret_ref: str) -> bytes | None:
        """Return the secret, or ``None`` when it is missing or too weak (fail closed)."""


def _accept(value: str | None) -> bytes | None:
    if value is None:
        return None
    encoded = value.encode()
    if len(encoded) < MIN_SECRET_BYTES:
        return None
    return encoded


class EnvSecretResolver:
    """Resolve ``env:LUMA_INGEST_SECRET_*`` references from the process environment."""

    def __init__(self, environ: Mapping[str, str] | None = None) -> None:
        self._environ = os.environ if environ is None else environ

    def resolve(self, secret_ref: str) -> bytes | None:
        if not secret_ref.startswith(ENV_PREFIX):
            return None
        name = secret_ref.removeprefix(ENV_PREFIX)
        if not name.startswith(ALLOWED_ENV_PREFIX):
            return None
        return _accept(self._environ.get(name))


class StaticSecretResolver:
    """In-memory resolver for tests and fixtures only."""

    def __init__(self, secrets: Mapping[str, str]) -> None:
        self._secrets = dict(secrets)

    def resolve(self, secret_ref: str) -> bytes | None:
        return _accept(self._secrets.get(secret_ref))

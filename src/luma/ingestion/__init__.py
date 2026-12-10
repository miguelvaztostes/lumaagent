"""Event Gateway: authenticated, idempotent ingestion of external operational events."""

from luma.ingestion.errors import (
    AuthenticationFailed,
    IngestionError,
    NonceConflict,
    PayloadRejected,
    TenantUnavailable,
    UnknownResource,
)
from luma.ingestion.secrets import EnvSecretResolver, SecretResolver, StaticSecretResolver
from luma.ingestion.service import IngestedEvent, IngestionResult, IngestionService
from luma.ingestion.signing import (
    MAX_BODY_BYTES,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    TIMESTAMP_TOLERANCE,
    SignedRequest,
    sign,
)

__all__ = [
    "MAX_BODY_BYTES",
    "NONCE_HEADER",
    "SIGNATURE_HEADER",
    "TIMESTAMP_HEADER",
    "TIMESTAMP_TOLERANCE",
    "AuthenticationFailed",
    "EnvSecretResolver",
    "IngestedEvent",
    "IngestionError",
    "IngestionResult",
    "IngestionService",
    "NonceConflict",
    "PayloadRejected",
    "SecretResolver",
    "SignedRequest",
    "StaticSecretResolver",
    "TenantUnavailable",
    "UnknownResource",
    "sign",
]

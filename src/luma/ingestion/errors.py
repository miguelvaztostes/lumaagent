"""Ingestion failures. Messages are safe to return to the caller and never echo secrets."""


class IngestionError(Exception):
    """Base error; ``public_message`` is the only text exposed over HTTP."""

    public_message = "event rejected"


class AuthenticationFailed(IngestionError):
    """Unknown integration, missing secret, bad signature or stale timestamp.

    All causes share one public message so the endpoint is not an oracle for which check failed.
    """

    public_message = "authentication failed"


class TenantUnavailable(IngestionError):
    public_message = "tenant is not accepting events"


class NonceConflict(IngestionError):
    public_message = "nonce was already used with a different body"


class PayloadRejected(IngestionError):
    public_message = "payload does not match the source contract"


class UnknownResource(IngestionError):
    public_message = "event references a resource that is not registered for this integration"

"""HMAC request signing: integrity, origin authentication and freshness.

Signature: ``v1=<hex(HMAC-SHA256(secret, f"{timestamp}.{nonce}." + body))>``.
"""

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from luma.ingestion.errors import AuthenticationFailed

TIMESTAMP_HEADER = "X-Luma-Timestamp"
NONCE_HEADER = "X-Luma-Nonce"
SIGNATURE_HEADER = "X-Luma-Signature"
SIGNATURE_VERSION = "v1"
TIMESTAMP_TOLERANCE = timedelta(minutes=5)
MAX_BODY_BYTES = 256 * 1024

_TIMESTAMP = re.compile(r"^[0-9]{1,12}$")
_NONCE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_SIGNATURE = re.compile(r"^v1=[0-9a-f]{64}$")


def _signing_input(timestamp: str, nonce: str, body: bytes) -> bytes:
    return f"{timestamp}.{nonce}.".encode() + body


def sign(secret: bytes, timestamp: str, nonce: str, body: bytes) -> str:
    """Compute the signature header value. Used by tests and by trusted senders."""
    digest = hmac.new(secret, _signing_input(timestamp, nonce, body), hashlib.sha256)
    return f"{SIGNATURE_VERSION}={digest.hexdigest()}"


@dataclass(frozen=True, slots=True)
class SignedRequest:
    """Raw, still untrusted, authentication material from the HTTP request."""

    timestamp: str | None
    nonce: str | None
    signature: str | None
    body: bytes

    @property
    def body_sha256(self) -> str:
        return hashlib.sha256(self.body).hexdigest()

    def verify(self, secret: bytes, now: datetime) -> datetime:
        """Fail closed unless the request is well-formed, fresh and correctly signed.

        Returns the signed timestamp as an aware UTC datetime.
        """
        if self.timestamp is None or self.nonce is None or self.signature is None:
            raise AuthenticationFailed
        if not _TIMESTAMP.fullmatch(self.timestamp) or not _NONCE.fullmatch(self.nonce):
            raise AuthenticationFailed
        if not _SIGNATURE.fullmatch(self.signature):
            raise AuthenticationFailed
        if len(self.body) > MAX_BODY_BYTES:
            raise AuthenticationFailed

        expected = sign(secret, self.timestamp, self.nonce, self.body)
        if not hmac.compare_digest(expected, self.signature):
            raise AuthenticationFailed

        try:
            signed_at = datetime.fromtimestamp(int(self.timestamp), tz=UTC)
        except (OverflowError, OSError, ValueError) as error:
            raise AuthenticationFailed from error
        if abs(now - signed_at) > TIMESTAMP_TOLERANCE:
            raise AuthenticationFailed
        return signed_at

from datetime import UTC, datetime, timedelta

import pytest

from luma.ingestion import MAX_BODY_BYTES, AuthenticationFailed, SignedRequest, sign
from luma.ingestion.secrets import EnvSecretResolver, StaticSecretResolver

SECRET = b"s" * 32
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TS = str(int(NOW.timestamp()))
NONCE = "nonce-0123456789abcdef"
BODY = b'{"ok":true}'


def signed(**overrides: object) -> SignedRequest:
    values: dict[str, object] = {
        "timestamp": TS,
        "nonce": NONCE,
        "signature": sign(SECRET, TS, NONCE, BODY),
        "body": BODY,
    }
    values.update(overrides)
    return SignedRequest(**values)  # type: ignore[arg-type]


def test_valid_signature_returns_signed_time() -> None:
    assert signed().verify(SECRET, NOW + timedelta(seconds=30)) == NOW


@pytest.mark.parametrize(
    "overrides",
    [
        {"timestamp": None},
        {"nonce": None},
        {"signature": None},
        {"timestamp": "12.5"},
        {"timestamp": "9" * 13},
        {"nonce": "short"},
        {"nonce": "has spaces in the nonce value"},
        {"signature": "sha256=" + "0" * 64},
        {"signature": "v1=" + "0" * 64},
        {"body": b'{"ok":false}'},
    ],
)
def test_malformed_or_tampered_requests_fail_closed(overrides: dict[str, object]) -> None:
    with pytest.raises(AuthenticationFailed):
        signed(**overrides).verify(SECRET, NOW)


def test_wrong_secret_is_rejected() -> None:
    with pytest.raises(AuthenticationFailed):
        signed().verify(b"x" * 32, NOW)


@pytest.mark.parametrize("skew", [timedelta(minutes=6), timedelta(minutes=-6)])
def test_timestamp_outside_tolerance_is_rejected(skew: timedelta) -> None:
    with pytest.raises(AuthenticationFailed):
        signed().verify(SECRET, NOW + skew)


def test_unrepresentable_timestamp_is_rejected() -> None:
    huge = "999999999999"
    request = signed(timestamp=huge, signature=sign(SECRET, huge, NONCE, BODY))
    with pytest.raises(AuthenticationFailed):
        request.verify(SECRET, NOW)


def test_oversized_body_is_rejected_even_if_signed() -> None:
    body = b"x" * (MAX_BODY_BYTES + 1)
    request = signed(body=body, signature=sign(SECRET, TS, NONCE, body))
    with pytest.raises(AuthenticationFailed):
        request.verify(SECRET, NOW)


def test_env_resolver_only_reads_allowed_names_and_strong_secrets() -> None:
    environ = {
        "LUMA_INGEST_SECRET_ZBX": "z" * 32,
        "LUMA_INGEST_SECRET_WEAK": "short",
        "DATABASE_PASSWORD": "p" * 40,
    }
    resolver = EnvSecretResolver(environ)

    assert resolver.resolve("env:LUMA_INGEST_SECRET_ZBX") == b"z" * 32
    assert resolver.resolve("env:LUMA_INGEST_SECRET_WEAK") is None
    assert resolver.resolve("env:LUMA_INGEST_SECRET_MISSING") is None
    assert resolver.resolve("env:DATABASE_PASSWORD") is None
    assert resolver.resolve("vault:LUMA_INGEST_SECRET_ZBX") is None


def test_static_resolver_rejects_weak_secrets() -> None:
    resolver = StaticSecretResolver({"a": "a" * 32, "b": "b"})
    assert resolver.resolve("a") == b"a" * 32
    assert resolver.resolve("b") is None
    assert resolver.resolve("c") is None

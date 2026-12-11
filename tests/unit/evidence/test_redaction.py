"""Anti-leak layer (T37, ADR 0020)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from luma.connectors import AlertSummary, Capability, ConnectorResult, LogLine, ResultStatus
from luma.domain import RedactionLevel
from luma.evidence.redaction import (
    MASK,
    clear_known_secrets,
    redact,
    register_known_secrets,
    register_secrets_from_environment,
)
from luma.tools.broker import sanitize_result

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _isolated_registry() -> Iterator[None]:
    clear_known_secrets()
    yield
    clear_known_secrets()


@pytest.mark.parametrize(
    "leak",
    [
        "AKIAABCDEFGHIJKLMNOP",
        "ASIAABCDEFGHIJKLMNOP",
        "ghp_" + "a" * 36,
        "glpat-" + "b" * 20,
        "sk-ant-" + "c" * 40,
        "sk-proj-" + "d" * 40,
        "AIza" + "e" * 35,
        "AccountKey=" + "f" * 40,
        "Authorization: Basic dXNlcjpwYXNzd29yZA==",
        "Authorization: Bearer abcdefghijklmnop",
        "postgres://luma:hunter2hunter2@db:5432/x",
        "client_secret=abc123def456",
        "DB_PASSWORD: s3cr3t-value",
        "cpf 123.456.789-09",
        "cnpj 12.345.678/0001-95",
        "cartao 4111 1111 1111 1111",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n-----END OPENSSH PRIVATE KEY-----",
        "-----BEGIN RSA PRIVATE KEY----- truncated",
        "contato admin@cliente.com.br",
    ],
)
def test_known_formats_are_masked(leak: str) -> None:
    result = redact(f"antes {leak}\ndepois")
    assert result.level is RedactionLevel.MASKED
    assert MASK in result.text
    assert "depois" in result.text


@pytest.mark.parametrize(
    "safe",
    [
        "cpu 97.5% em lente-web-01 desde 12:00",
        "pedido 1234 5678 9012 3456 com 16 digitos que nao passa no Luhn",
        "load1=0.42 used_pct./var=88 tcp_listen=12",
        "0000 0000 0000 0000",
    ],
)
def test_operational_text_is_kept(safe: str) -> None:
    assert redact(safe).text == safe


def test_registered_secret_values_are_scrubbed_exactly() -> None:
    secret = "zbx-token-0123456789abcdef"
    count = register_secrets_from_environment(
        {
            "LUMA_CONNECTOR_SECRET_ZABBIX": secret,
            "LUMA_CONNECTOR_SECRET_SHORT": "short",
            "HOME": "/home/luma-should-not-register",
        }
    )
    assert count == 1
    text = f"erro ao chamar api com {secret} no corpo"
    assert redact(text).text == f"erro ao chamar api com {MASK} no corpo"
    assert register_known_secrets(["another-long-secret-1"]) == 2


def test_broker_choke_point_sanitizes_every_string_field() -> None:
    secret = "pg-monitor-password-xyz"
    register_known_secrets([secret])
    result = ConnectorResult(
        status=ResultStatus.OK,
        capability=Capability.LIST_ALERTS,
        provider="zabbix",
        source_ref=f"zabbix:host/x?token={secret}",
        retrieved_at=NOW,
        attributes={"dsn": f"postgres://u:{secret}@db/x", "load1": "0.4"},
        alerts=(
            AlertSummary(
                external_id="1",
                title="Falha login admin@cliente.com",
                severity="high",
                started_at=NOW,
            ),
        ),
        log_lines=(LogLine(at=NOW, message=f"password={secret} rejected"),),
    )
    clean = sanitize_result(result)
    dumped = clean.model_dump_json()
    assert secret not in dumped
    assert "admin@cliente.com" not in dumped
    assert clean.attributes["load1"] == "0.4"
    assert clean.alerts[0].severity == "high"

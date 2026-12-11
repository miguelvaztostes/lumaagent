"""PostgreSQL diagnostic connector against the real test database (T35)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

import psycopg
import pytest
from pydantic import SecretStr, ValidationError

from luma.connectors import Capability, ResultStatus, Target
from luma.connectors.postgres import (
    DIAGNOSTIC_CATALOG,
    PostgresClient,
    PostgresConnection,
    PostgresConnector,
    build_postgres_connector,
)
from luma.connectors.postgres.client import SESSION_OPTIONS
from luma.tools import TOOLS
from luma.tools.registry import QueryDiagnosticArguments

MONITOR_USER = "luma_test_monitor"
MONITOR_PASSWORD = "monitor_only_" + "x" * 8


def _admin(url: str) -> dict[str, Any]:
    parsed = urlparse(url.replace("postgresql+psycopg", "postgresql"))
    return {
        "host": parsed.hostname,
        "port": parsed.port or 5432,
        "user": parsed.username,
        "password": parsed.password,
        "dbname": parsed.path.lstrip("/"),
    }


@pytest.fixture(scope="module")
def admin(database_urls: tuple[str, str]) -> dict[str, Any]:
    return _admin(database_urls[0])


@pytest.fixture(scope="module")
def monitor(admin: dict[str, Any]) -> Iterator[dict[str, Any]]:
    with psycopg.connect(**admin, autocommit=True) as conn:
        conn.execute(f"DROP ROLE IF EXISTS {MONITOR_USER}")
        conn.execute(f"CREATE ROLE {MONITOR_USER} LOGIN PASSWORD '{MONITOR_PASSWORD}'")
        conn.execute(f"GRANT pg_monitor TO {MONITOR_USER}")
    yield dict(admin, user=MONITOR_USER, password=MONITOR_PASSWORD)
    with psycopg.connect(**admin, autocommit=True) as conn:
        conn.execute(f"DROP ROLE IF EXISTS {MONITOR_USER}")


def _connector(params: dict[str, Any], **overrides: Any) -> PostgresConnector:
    client = PostgresClient(
        host=params["host"],
        port=params["port"],
        user=overrides.pop("user", params["user"]),
        password=SecretStr(overrides.pop("password", params["password"])),
        sslmode="disable",
        health_database=params["dbname"],
        **overrides,
    )
    return PostgresConnector(client)


def _target(params: dict[str, Any]) -> Target:
    return Target(provider="postgres", external_id=params["dbname"])


def test_every_catalog_template_runs_with_a_pg_monitor_user(monitor: dict[str, Any]) -> None:
    connector = _connector(monitor)
    assert connector.health().status is ResultStatus.OK
    for key in DIAGNOSTIC_CATALOG:
        result = connector.query_diagnostic(_target(monitor), key)
        assert result.status is ResultStatus.OK, key
        assert result.capability is Capability.QUERY_DIAGNOSTIC
        assert result.attributes["template"] == key
        assert all(
            value.replace(".", "", 1).lstrip("-").isdigit()
            for name, value in result.attributes.items()
            if name != "template"
        )
    connections = connector.query_diagnostic(_target(monitor), "connections")
    assert int(connections.attributes["total"]) >= 1
    assert int(connections.attributes["max_connections"]) > 0


def test_superuser_is_refused(admin: dict[str, Any]) -> None:
    result = _connector(admin).query_diagnostic(_target(admin), "connections")
    assert result.status is ResultStatus.ERROR
    assert result.detail == "privileged role refused"
    assert not result.attributes


def test_session_is_read_only_and_bounded(monitor: dict[str, Any]) -> None:
    seen: list[dict[str, Any]] = []

    def spy(**params: Any) -> psycopg.Connection[Any]:
        seen.append(params)
        return psycopg.connect(**params)

    connector = _connector(monitor, connect=spy)
    assert connector.query_diagnostic(_target(monitor), "database_size").status is ResultStatus.OK
    params = seen[0]
    assert params["options"] == SESSION_OPTIONS.format(ms=5000)
    assert params["application_name"] == "luma-agent"
    with psycopg.connect(**params) as conn, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("CREATE TEMP TABLE luma_should_fail (id int)")


def test_bad_credentials_and_names_fail_without_leaking(monitor: dict[str, Any]) -> None:
    unreachable = dict(monitor, port=1)
    connector = _connector(unreachable, timeout_seconds=1)
    result = connector.query_diagnostic(_target(monitor), "connections")
    assert result.status is ResultStatus.ERROR
    assert result.detail == "postgres query failed"
    assert MONITOR_PASSWORD not in (result.detail or "")
    assert _connector(unreachable, timeout_seconds=1).health().status is ResultStatus.ERROR
    bad_name = _connector(monitor).query_diagnostic(
        Target(provider="postgres", external_id="x; DROP TABLE t"), "connections"
    )
    assert bad_name.status is ResultStatus.ERROR
    assert bad_name.detail == "invalid database name"
    unknown = _connector(monitor).query_diagnostic(_target(monitor), "pg_shadow")
    assert unknown.status is ResultStatus.NO_DATA


def test_tool_schema_accepts_only_catalog_style_keys() -> None:
    spec = TOOLS["query_diagnostic"]
    assert spec.capability is Capability.QUERY_DIAGNOSTIC
    assert QueryDiagnosticArguments.model_validate({"template": "connections"})
    for bad in ({"template": "SELECT 1"}, {"template": "connections", "sql": "x"}, {}):
        with pytest.raises(ValidationError):
            QueryDiagnosticArguments.model_validate(bad)


def test_connection_settings_are_fail_closed(monitor: dict[str, Any]) -> None:
    base = {"tenant_id": str(uuid4()), "host": "db.internal", "user": "luma_monitor"}
    with pytest.raises(ValidationError):
        PostgresConnection.model_validate(dict(base, sslmode="disable"), strict=False)
    with pytest.raises(ValidationError):
        PostgresConnection.model_validate(dict(base, password_ref="literal-password"), strict=False)
    with pytest.raises(ValidationError):
        PostgresConnection.model_validate(dict(base, host="db; rm -rf"), strict=False)
    connection = PostgresConnection.model_validate(
        dict(base, password_ref="env:LUMA_CONNECTOR_SECRET_PG"), strict=False
    )
    with pytest.raises(ValueError):
        build_postgres_connector(connection, lambda _ref: None)
    built = build_postgres_connector(connection, lambda _ref: "secret")
    assert built.capabilities() == {Capability.HEALTH, Capability.QUERY_DIAGNOSTIC}

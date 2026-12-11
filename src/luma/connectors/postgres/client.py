"""Defensive, read-only PostgreSQL session used only by the diagnostic catalog."""

import re
from collections.abc import Callable, Mapping
from typing import Any

import psycopg
from pydantic import SecretStr

from luma.connectors.postgres.catalog import DIAGNOSTIC_CATALOG

DATNAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_\-]{0,62}$")
DEFAULT_TIMEOUT_SECONDS = 5
SESSION_OPTIONS = (
    "-c default_transaction_read_only=on "
    "-c statement_timeout={ms} "
    "-c lock_timeout=1000 "
    "-c idle_in_transaction_session_timeout=10000"
)
ROLE_CHECK = """
SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls
FROM pg_roles WHERE rolname = current_user
"""


class PostgresError(Exception):
    """Generic failure; never carries server messages, DSNs or credentials."""


Connect = Callable[..., Any]


class PostgresClient:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        password: SecretStr | None,
        sslmode: str = "require",
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        health_database: str = "postgres",
        connect: Connect = psycopg.connect,
    ) -> None:
        if not DATNAME.fullmatch(health_database):
            raise ValueError("invalid health database name")
        self._params: dict[str, Any] = {
            "host": host,
            "port": port,
            "user": user,
            "dbname": health_database,
            "sslmode": sslmode,
            "connect_timeout": timeout_seconds,
            "application_name": "luma-agent",
            "options": SESSION_OPTIONS.format(ms=timeout_seconds * 1000),
        }
        self._password = password
        self._connect = connect

    def run(self, template_key: str, datname: str) -> Mapping[str, Any] | None:
        template = DIAGNOSTIC_CATALOG.get(template_key)
        if template is None:
            raise PostgresError("template not in catalog")
        if not DATNAME.fullmatch(datname):
            raise PostgresError("invalid database name")
        params = dict(self._params, dbname=datname)
        if self._password is not None:
            params["password"] = self._password.get_secret_value()
        try:
            with self._connect(**params) as conn:
                conn.read_only = True
                with conn.cursor() as cur:
                    cur.execute(ROLE_CHECK)
                    role = cur.fetchone()
                    if role is None or any(bool(flag) for flag in role):
                        raise PostgresError("privileged role refused")
                    cur.execute(template.sql, {"datname": datname})
                    row = cur.fetchone()
                    names = [column.name for column in cur.description or ()]
                conn.rollback()
        except PostgresError:
            raise
        except Exception as error:
            raise PostgresError("postgres query failed") from error
        if row is None:
            return None
        return dict(zip(names, row, strict=True))

    def version(self) -> str:
        params = dict(self._params)
        if self._password is not None:
            params["password"] = self._password.get_secret_value()
        try:
            with self._connect(**params) as conn:
                conn.read_only = True
                with conn.cursor() as cur:
                    cur.execute("SHOW server_version_num")
                    row = cur.fetchone()
                conn.rollback()
        except Exception as error:
            raise PostgresError("postgres unavailable") from error
        return str(row[0]) if row else ""

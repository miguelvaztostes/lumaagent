"""Create the disposable app role, migrate the test database and grant least privilege."""

from __future__ import annotations

import os
import re

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy.engine import URL, make_url

SAFE_ROLE = re.compile(r"^luma_test_[a-z0-9_]+$")


def required_url(name: str) -> URL:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} is required")
    return make_url(value)


def psycopg_url(url: URL) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def validate_test_scope(admin_url: URL, app_url: URL) -> None:
    if admin_url.database != app_url.database or admin_url.host != app_url.host:
        raise RuntimeError("admin and app URLs must target the same test database")
    if not admin_url.database or not admin_url.database.endswith("_test"):
        raise RuntimeError("refusing to bootstrap a database whose name does not end in _test")
    if not app_url.username or not SAFE_ROLE.fullmatch(app_url.username):
        raise RuntimeError("test app role must match luma_test_[a-z0-9_]+")
    if not app_url.password:
        raise RuntimeError("test app role requires a disposable password")


def ensure_app_role(admin_url: URL, app_url: URL) -> None:
    role = app_url.username
    password = app_url.password
    assert role is not None
    assert password is not None

    with (
        psycopg.connect(psycopg_url(admin_url), autocommit=True) as connection,
        connection.cursor() as cursor,
    ):
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
        if cursor.fetchone() is None:
            cursor.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN PASSWORD {} "
                    "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
                ).format(sql.Identifier(role), sql.Literal(password))
            )
        else:
            cursor.execute(
                sql.SQL(
                    "ALTER ROLE {} WITH LOGIN PASSWORD {} "
                    "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
                ).format(sql.Identifier(role), sql.Literal(password))
            )


def run_migrations(admin_url: URL) -> None:
    config = Config("alembic.ini")
    config.set_main_option(
        "sqlalchemy.url",
        admin_url.render_as_string(hide_password=False).replace("%", "%%"),
    )
    command.upgrade(config, "head")


def grant_app_permissions(admin_url: URL, app_url: URL) -> None:
    role = app_url.username
    assert role is not None

    with (
        psycopg.connect(psycopg_url(admin_url), autocommit=True) as connection,
        connection.cursor() as cursor,
    ):
        cursor.execute(
            sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role))
        )
        cursor.execute(
            sql.SQL(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}"
            ).format(sql.Identifier(role))
        )
        cursor.execute(
            sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {}").format(
                sql.Identifier(role)
            )
        )


def main() -> None:
    admin_url = required_url("LUMA_TEST_MIGRATION_DATABASE_URL")
    app_url = required_url("LUMA_TEST_DATABASE_URL")
    validate_test_scope(admin_url, app_url)
    ensure_app_role(admin_url, app_url)
    run_migrations(admin_url)
    grant_app_permissions(admin_url, app_url)


if __name__ == "__main__":
    main()

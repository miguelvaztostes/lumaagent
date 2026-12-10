from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from luma.persistence import build_engine, build_session_factory

TABLES = (
    "action_events",
    "action_plans",
    "maturity_stages",
    "artifact_versions",
    "artifacts",
    "work_sessions",
    "investigation_feedback",
    "investigation_transitions",
    "change_events",
    "topology_dependencies",
    "topology_service_resources",
    "topology_services",
    "knowledge_runbooks",
    "ingest_nonces",
    "ingest_integrations",
    "investigation_checkpoints",
    "investigation_jobs",
    "hypotheses",
    "evidence",
    "events",
    "investigations",
    "resources",
    "tenants",
)


def required_database_url(name: str) -> str:
    value = os.getenv(name)
    if not value:
        pytest.fail(
            f"{name} is required; start deploy/compose.test.yml and prepare the test database"
        )
    return value


@pytest.fixture(scope="session")
def database_urls() -> tuple[str, str]:
    return (
        required_database_url("LUMA_TEST_MIGRATION_DATABASE_URL"),
        required_database_url("LUMA_TEST_DATABASE_URL"),
    )


@pytest.fixture
def database(
    database_urls: tuple[str, str],
) -> Iterator[tuple[Engine, sessionmaker[Session], str]]:
    admin_url, app_url = database_urls
    admin_engine = build_engine(admin_url)
    app_engine = build_engine(app_url)
    tables = ", ".join(TABLES)

    with admin_engine.begin() as connection:
        connection.execute(text(f"TRUNCATE TABLE {tables} CASCADE"))

    yield app_engine, build_session_factory(app_engine), app_url

    app_engine.dispose()
    with admin_engine.begin() as connection:
        connection.execute(text(f"TRUNCATE TABLE {tables} CASCADE"))
    admin_engine.dispose()

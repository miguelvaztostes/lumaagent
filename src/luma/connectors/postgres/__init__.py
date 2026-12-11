"""Read-only PostgreSQL diagnostics from a closed catalog of statistics views."""

from luma.connectors.postgres.catalog import DIAGNOSTIC_CATALOG, DiagnosticTemplate
from luma.connectors.postgres.client import PostgresClient, PostgresError
from luma.connectors.postgres.connector import PostgresConnector
from luma.connectors.postgres.settings import PostgresConnection, build_postgres_connector

__all__ = [
    "DIAGNOSTIC_CATALOG",
    "DiagnosticTemplate",
    "PostgresClient",
    "PostgresConnection",
    "PostgresConnector",
    "PostgresError",
    "build_postgres_connector",
]

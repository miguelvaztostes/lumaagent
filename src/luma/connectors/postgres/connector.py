"""Read-only PostgreSQL diagnostic connector: health and query_diagnostic from the catalog."""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from luma.connectors.base import BaseConnector
from luma.connectors.contracts import Capability, ConnectorResult, ResultStatus, Target
from luma.connectors.postgres.catalog import DIAGNOSTIC_CATALOG
from luma.connectors.postgres.client import PostgresClient, PostgresError

PROVIDER = "postgres"
MIN_SERVER_VERSION_NUM = 130000


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _number(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None if value is None else str(int(value))
    if isinstance(value, int | float | Decimal):
        return str(value)[:32]
    return None


class PostgresConnector(BaseConnector):
    def __init__(self, client: PostgresClient, clock: Callable[[], datetime] = _utc_now) -> None:
        super().__init__(PROVIDER, clock)
        self._client = client

    def capabilities(self) -> frozenset[Capability]:
        return frozenset({Capability.HEALTH, Capability.QUERY_DIAGNOSTIC})

    def _result(self, capability: Capability, ref: str, **values: Any) -> ConnectorResult:
        return ConnectorResult(
            capability=capability,
            provider=PROVIDER,
            source_ref=f"postgres:{ref}"[:512],
            retrieved_at=self._clock(),
            **values,
        )

    def health(self) -> ConnectorResult:
        try:
            version = self._client.version()
        except PostgresError as error:
            return self._result(
                Capability.HEALTH, "server", status=ResultStatus.ERROR, detail=str(error)
            )
        if not version.isdigit() or int(version) < MIN_SERVER_VERSION_NUM:
            return self._result(
                Capability.HEALTH,
                "server",
                status=ResultStatus.ERROR,
                detail="unsupported postgres version",
            )
        return self._result(
            Capability.HEALTH,
            "server",
            status=ResultStatus.OK,
            attributes={"server_version_num": version},
        )

    def query_diagnostic(self, target: Target, template: str) -> ConnectorResult:
        ref = f"db/{target.external_id}/{template}"
        if template not in DIAGNOSTIC_CATALOG:
            return self._result(
                Capability.QUERY_DIAGNOSTIC,
                ref,
                status=ResultStatus.NO_DATA,
                detail="template not in catalog",
            )
        try:
            row = self._client.run(template, target.external_id)
        except PostgresError as error:
            return self._result(
                Capability.QUERY_DIAGNOSTIC, ref, status=ResultStatus.ERROR, detail=str(error)
            )
        if row is None:
            return self._result(Capability.QUERY_DIAGNOSTIC, ref, status=ResultStatus.NO_DATA)
        attributes = {"template": template}
        for name, value in row.items():
            number = _number(value)
            if number is not None:
                attributes[str(name)[:64]] = number
        return self._result(
            Capability.QUERY_DIAGNOSTIC, ref, status=ResultStatus.OK, attributes=attributes
        )

"""Read-only server diagnostics through the forced-command probe (ADR 0019)."""

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from luma.connectors.base import BaseConnector
from luma.connectors.contracts import Capability, ConnectorResult, ResultStatus, Target
from luma.connectors.ssh.client import SERVER_CATALOG, SshError

PROVIDER = "ssh"
LINE = re.compile(r"^([a-z0-9_.@:/\-]{1,64})=([A-Za-z0-9_.:/@ \-]{0,120})$")
MAX_ATTRIBUTES = 60


class ProbeClient(Protocol):
    def knows(self, host: str) -> bool: ...

    def run(self, host: str, template: str) -> str: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


def parse_probe_output(text: str) -> tuple[dict[str, str], bool]:
    attributes: dict[str, str] = {}
    truncated = False
    for raw in text.splitlines():
        match = LINE.fullmatch(raw.strip())
        if match is None:
            continue
        if len(attributes) >= MAX_ATTRIBUTES:
            truncated = True
            break
        attributes[match.group(1)] = match.group(2)
    return attributes, truncated


class SshConnector(BaseConnector):
    def __init__(self, client: ProbeClient, clock: Callable[[], datetime] = _utc_now) -> None:
        super().__init__(PROVIDER, clock)
        self._client = client

    def capabilities(self) -> frozenset[Capability]:
        return frozenset({Capability.QUERY_DIAGNOSTIC})

    def _result(self, ref: str, **values: Any) -> ConnectorResult:
        return ConnectorResult(
            capability=Capability.QUERY_DIAGNOSTIC,
            provider=PROVIDER,
            source_ref=f"ssh:{ref}"[:512],
            retrieved_at=self._clock(),
            **values,
        )

    def query_diagnostic(self, target: Target, template: str) -> ConnectorResult:
        ref = f"host/{target.external_id}/{template}"
        if template not in SERVER_CATALOG:
            return self._result(ref, status=ResultStatus.NO_DATA, detail="template not in catalog")
        if not self._client.knows(target.external_id):
            return self._result(ref, status=ResultStatus.ERROR, detail="host key not pinned")
        try:
            output = self._client.run(target.external_id, template)
        except SshError as error:
            return self._result(ref, status=ResultStatus.ERROR, detail=str(error))
        attributes, truncated = parse_probe_output(output)
        if "error" in attributes:
            return self._result(ref, status=ResultStatus.ERROR, detail="server probe error")
        if not attributes or "unsupported" in attributes:
            return self._result(
                ref,
                status=ResultStatus.NO_DATA,
                detail="not available on this server" if attributes else None,
            )
        attributes["template"] = template
        return self._result(ref, status=ResultStatus.OK, attributes=attributes, truncated=truncated)

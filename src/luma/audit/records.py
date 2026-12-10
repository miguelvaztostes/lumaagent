"""Sanitized audit records. Raw arguments and tool output are never stored here."""

import threading
from typing import Annotated, Protocol
from uuid import UUID

from pydantic import Field

from luma.domain.base import AwareDateTime, DomainModel
from luma.policies import DenyReason


class ToolAuditRecord(DomainModel):
    call_id: UUID
    tenant_id: UUID
    investigation_id: UUID
    principal: Annotated[str, Field(min_length=1, max_length=128)]
    tool: Annotated[str, Field(max_length=64)]
    tool_version: int | None
    resource_id: UUID | None
    arguments_fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    allowed: bool
    reason: DenyReason | None
    policy_version: int
    result_status: str | None
    started_at: AwareDateTime
    duration_ms: Annotated[int, Field(ge=0)]


class AuditSink(Protocol):
    def record(self, entry: ToolAuditRecord) -> None: ...


class InMemoryAuditSink:
    """Append-only sink for tests and local runs."""

    def __init__(self) -> None:
        self._entries: list[ToolAuditRecord] = []
        self._lock = threading.Lock()

    def record(self, entry: ToolAuditRecord) -> None:
        with self._lock:
            self._entries.append(entry)

    @property
    def entries(self) -> tuple[ToolAuditRecord, ...]:
        with self._lock:
            return tuple(self._entries)

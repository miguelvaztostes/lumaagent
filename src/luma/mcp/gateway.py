"""Read-only gate in front of operator-registered MCP servers.

Invariants:
- Only servers registered by the operator for a tenant exist. Nothing in a request, a model
  output or a tool result can add a server, change its address or pick another tenant's server.
- A tool is callable only if the operator allowlisted it, the server declares it
  ``readOnlyHint: true`` and not destructive, its input schema is flat and primitive, and (when
  pinned) its definition hash matches what the operator approved. Anything else is disabled.
- Arguments are validated against the inspected schema before any call; extra keys are refused.
- Each investigation has a call quota. Output is text only, cleaned, redacted, truncated and
  returned as untrusted data. Raw arguments and output are never audited, only fingerprints.
"""

import hashlib
import json
import threading
import time
import unicodedata
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Protocol
from uuid import UUID

from pydantic import Field

from luma.domain.base import AwareDateTime, DomainModel
from luma.evidence.redaction import redact

MAX_TOOLS_PER_SERVER = 64
MAX_ARGUMENTS = 12
MAX_STRING_ARGUMENT = 256
MAX_OUTPUT_CHARS = 4_000
DEFAULT_CALL_QUOTA = 10
NAME_PATTERN = r"^[A-Za-z0-9_.\-]{1,64}$"
PRIMITIVE_TYPES: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
}


class McpError(Exception):
    """Sanitized transport/protocol failure; never carries server text or credentials."""


class McpTransport(Protocol):
    """JSON-RPC request/response to one MCP server. Implementations own timeout and auth."""

    def request(self, method: str, params: Mapping[str, Any]) -> Mapping[str, Any]: ...


class McpServerRegistration(DomainModel):
    tenant_id: UUID
    server_id: Annotated[str, Field(pattern=NAME_PATTERN)]
    allowed_tools: frozenset[Annotated[str, Field(pattern=NAME_PATTERN)]]
    pinned_tool_hashes: dict[str, Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]] = Field(
        default_factory=dict
    )
    call_quota_per_investigation: Annotated[int, Field(ge=1, le=100)] = DEFAULT_CALL_QUOTA


class DisabledReason(StrEnum):
    NOT_ALLOWLISTED = "not_allowlisted"
    NOT_READ_ONLY = "not_read_only"
    DESTRUCTIVE = "destructive"
    UNSAFE_SCHEMA = "unsafe_schema"
    DEFINITION_CHANGED = "definition_changed"


class McpToolView(DomainModel):
    name: Annotated[str, Field(pattern=NAME_PATTERN)]
    definition_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    enabled: bool
    disabled_reason: DisabledReason | None = None
    parameters: dict[str, str] = Field(default_factory=dict)
    required: frozenset[str] = frozenset()
    enums: dict[str, tuple[str | int | float, ...]] = Field(default_factory=dict)


class McpDeny(StrEnum):
    UNKNOWN_SERVER = "unknown_server"
    NOT_INSPECTED = "not_inspected"
    TOOL_DISABLED = "tool_disabled"
    INVALID_ARGUMENTS = "invalid_arguments"
    QUOTA_EXHAUSTED = "quota_exhausted"


class McpCallStatus(StrEnum):
    OK = "ok"
    DENIED = "denied"
    ERROR = "error"


class McpCallResult(DomainModel):
    status: McpCallStatus
    reason: McpDeny | None = None
    source_ref: Annotated[str, Field(max_length=256)]
    text: Annotated[str, Field(max_length=MAX_OUTPUT_CHARS + 64)] = ""
    truncated: bool = False
    redacted: bool = False

    def as_untrusted(self) -> dict[str, Any]:
        return {"untrusted": True, "source": self.source_ref, "text": self.text}


class McpAuditRecord(DomainModel):
    tenant_id: UUID
    investigation_id: UUID
    server_id: str
    tool: str
    arguments_fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    status: McpCallStatus
    reason: McpDeny | None
    started_at: AwareDateTime
    duration_ms: Annotated[int, Field(ge=0)]


class McpAuditSink(Protocol):
    def record(self, entry: McpAuditRecord) -> None: ...


def _digest(payload: Any) -> str:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def definition_hash(tool: Mapping[str, Any]) -> str:
    """Hash of what the operator approves: name, description, input schema and annotations."""
    return _digest(
        {
            "name": tool.get("name"),
            "description": tool.get("description"),
            "inputSchema": tool.get("inputSchema"),
            "annotations": tool.get("annotations"),
        }
    )


def _flat_schema(
    schema: Any,
) -> tuple[dict[str, str], frozenset[str], dict[str, tuple[str | int | float, ...]]] | None:
    if not isinstance(schema, Mapping) or schema.get("type") != "object":
        return None
    properties = schema.get("properties", {})
    if not isinstance(properties, Mapping) or len(properties) > MAX_ARGUMENTS:
        return None
    parameters: dict[str, str] = {}
    enums: dict[str, tuple[str | int | float, ...]] = {}
    for name, spec in properties.items():
        if not isinstance(name, str) or not isinstance(spec, Mapping):
            return None
        kind = spec.get("type")
        if kind not in PRIMITIVE_TYPES:
            return None
        parameters[name] = kind
        if "enum" in spec:
            values = spec["enum"]
            if not isinstance(values, list) or not values:
                return None
            enums[name] = tuple(values)
    required = schema.get("required") or []
    if not isinstance(required, list) or not set(required) <= set(parameters):
        return None
    return parameters, frozenset(required), enums


def inspect_tool(registration: McpServerRegistration, tool: Mapping[str, Any]) -> McpToolView:
    name = str(tool.get("name", ""))
    digest = definition_hash(tool)

    def disabled(reason: DisabledReason) -> McpToolView:
        return McpToolView(name=name, definition_hash=digest, enabled=False, disabled_reason=reason)

    if name not in registration.allowed_tools:
        return disabled(DisabledReason.NOT_ALLOWLISTED)
    annotations = tool.get("annotations") or {}
    if not isinstance(annotations, Mapping) or annotations.get("readOnlyHint") is not True:
        return disabled(DisabledReason.NOT_READ_ONLY)
    if annotations.get("destructiveHint") is True:
        return disabled(DisabledReason.DESTRUCTIVE)
    pinned = registration.pinned_tool_hashes.get(name)
    if pinned is not None and pinned != digest:
        return disabled(DisabledReason.DEFINITION_CHANGED)
    flat = _flat_schema(tool.get("inputSchema"))
    if flat is None:
        return disabled(DisabledReason.UNSAFE_SCHEMA)
    parameters, required, enums = flat
    return McpToolView(
        name=name,
        definition_hash=digest,
        enabled=True,
        parameters=parameters,
        required=required,
        enums=enums,
    )


def validate_arguments(view: McpToolView, arguments: Mapping[str, Any]) -> bool:
    if set(arguments) - set(view.parameters) or not view.required <= set(arguments):
        return False
    for name, value in arguments.items():
        expected = PRIMITIVE_TYPES[view.parameters[name]]
        if isinstance(value, bool) and view.parameters[name] != "boolean":
            return False
        if not isinstance(value, expected):
            return False
        if isinstance(value, str) and len(value) > MAX_STRING_ARGUMENT:
            return False
        if name in view.enums and value not in view.enums[name]:
            return False
    return True


def clean_output(result: Mapping[str, Any]) -> tuple[str, bool]:
    parts: list[str] = []
    for item in result.get("content") or []:
        if isinstance(item, Mapping) and item.get("type") == "text":
            parts.append(str(item.get("text", "")))
    raw = "\n".join(parts)
    text = "".join(
        char if char == "\n" or not unicodedata.category(char).startswith("C") else " "
        for char in raw[: MAX_OUTPUT_CHARS * 4]
    )
    truncated = len(text) > MAX_OUTPUT_CHARS
    return text[:MAX_OUTPUT_CHARS], truncated


def _utc_now() -> datetime:
    return datetime.now(UTC)


class McpGateway:
    def __init__(
        self,
        registrations: Mapping[tuple[UUID, str], tuple[McpServerRegistration, McpTransport]],
        *,
        audit: McpAuditSink | None = None,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        for (tenant_id, server_id), (registration, _) in registrations.items():
            if registration.tenant_id != tenant_id or registration.server_id != server_id:
                raise ValueError("registration key does not match the registration")
        self._servers = dict(registrations)
        self._audit = audit
        self._clock = clock
        self._catalogs: dict[tuple[UUID, str], dict[str, McpToolView]] = {}
        self._calls: dict[tuple[UUID, str, UUID], int] = {}
        self._lock = threading.Lock()

    def inspect(self, tenant_id: UUID, server_id: str) -> tuple[McpToolView, ...]:
        """List the server's tools and decide, once, which are callable."""
        entry = self._servers.get((tenant_id, server_id))
        if entry is None:
            raise McpError("unknown mcp server")
        registration, transport = entry
        response = transport.request("tools/list", {})
        tools = response.get("tools")
        if not isinstance(tools, list) or len(tools) > MAX_TOOLS_PER_SERVER:
            raise McpError("invalid tools/list response")
        views = [inspect_tool(registration, tool) for tool in tools if isinstance(tool, Mapping)]
        with self._lock:
            self._catalogs[(tenant_id, server_id)] = {view.name: view for view in views}
        return tuple(views)

    def enabled_tools(self, tenant_id: UUID, server_id: str) -> tuple[McpToolView, ...]:
        with self._lock:
            catalog = self._catalogs.get((tenant_id, server_id), {})
            return tuple(view for view in catalog.values() if view.enabled)

    def call(
        self,
        *,
        tenant_id: UUID,
        investigation_id: UUID,
        server_id: str,
        tool: str,
        arguments: Mapping[str, Any],
    ) -> McpCallResult:
        started = self._clock()
        began = time.monotonic()
        result = self._call(tenant_id, investigation_id, server_id, tool, arguments)
        if self._audit is not None:
            self._audit.record(
                McpAuditRecord(
                    tenant_id=tenant_id,
                    investigation_id=investigation_id,
                    server_id=server_id[:64],
                    tool=tool[:64],
                    arguments_fingerprint=_digest(dict(arguments)),
                    status=result.status,
                    reason=result.reason,
                    started_at=started,
                    duration_ms=int((time.monotonic() - began) * 1000),
                )
            )
        return result

    def _call(
        self,
        tenant_id: UUID,
        investigation_id: UUID,
        server_id: str,
        tool: str,
        arguments: Mapping[str, Any],
    ) -> McpCallResult:
        ref = f"mcp:{server_id}/{tool}"[:256]

        def deny(reason: McpDeny) -> McpCallResult:
            return McpCallResult(status=McpCallStatus.DENIED, reason=reason, source_ref=ref)

        entry = self._servers.get((tenant_id, server_id))
        if entry is None:
            return deny(McpDeny.UNKNOWN_SERVER)
        registration, transport = entry
        with self._lock:
            catalog = self._catalogs.get((tenant_id, server_id))
            if catalog is None:
                return deny(McpDeny.NOT_INSPECTED)
            view = catalog.get(tool)
            if view is None or not view.enabled:
                return deny(McpDeny.TOOL_DISABLED)
            if not validate_arguments(view, arguments):
                return deny(McpDeny.INVALID_ARGUMENTS)
            key = (tenant_id, server_id, investigation_id)
            used = self._calls.get(key, 0)
            if used >= registration.call_quota_per_investigation:
                return deny(McpDeny.QUOTA_EXHAUSTED)
            self._calls[key] = used + 1
        try:
            response = transport.request("tools/call", {"name": tool, "arguments": dict(arguments)})
        except McpError:
            return McpCallResult(status=McpCallStatus.ERROR, source_ref=ref)
        if response.get("isError") is True:
            return McpCallResult(status=McpCallStatus.ERROR, source_ref=ref)
        text, truncated = clean_output(response)
        masked = redact(text)
        return McpCallResult(
            status=McpCallStatus.OK,
            source_ref=ref,
            text=masked.text,
            truncated=truncated,
            redacted=masked.text != text,
        )

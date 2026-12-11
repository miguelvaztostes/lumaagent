"""Tool Broker: the only path from the investigator to a connector.

Order of checks (all fail closed):
deadline -> budget -> tenant quota -> known tool -> argument schema ->
resource in the caller's tenant -> tenant policy -> connector for (tenant, provider) ->
capability -> bounded execution -> provenance and sensitivity of the result ->
output limits -> audit.
"""

import hashlib
import json
import threading
from collections import OrderedDict, deque
from collections.abc import Callable
from concurrent.futures import Executor, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from luma.audit import AuditSink, ToolAuditRecord
from luma.connectors import (
    MAX_ITEMS,
    MAX_POINTS,
    Connector,
    ConnectorResult,
    ResultStatus,
    Target,
    unsupported,
)
from luma.domain import InvestigationBudget, Resource
from luma.domain.base import AwareDateTime, DomainModel
from luma.evidence.redaction import redact
from luma.policies import (
    DenyReason,
    PolicyDecision,
    PolicyRequest,
    ToolPolicy,
    evaluate,
    is_expired,
    sensitivity_allowed,
)
from luma.tools.registry import TOOLS, ToolArguments, ToolSpec

DEFAULT_TIMEOUT_SECONDS = 10.0
TRACKED_INVESTIGATIONS = 10_000


class TenantQuota:
    """Sliding-window cap on tool calls per tenant, so one tenant cannot exhaust a source."""

    def __init__(self, max_calls: int = 120, window: timedelta = timedelta(minutes=1)) -> None:
        if max_calls < 1:
            raise ValueError("max_calls must be positive")
        self._max = max_calls
        self._window = window
        self._calls: dict[UUID, deque[datetime]] = {}
        self._lock = threading.Lock()

    def try_acquire(self, tenant_id: UUID, now: datetime) -> bool:
        with self._lock:
            calls = self._calls.setdefault(tenant_id, deque())
            while calls and now - calls[0] >= self._window:
                calls.popleft()
            if len(calls) >= self._max:
                return False
            calls.append(now)
            return True


class ToolCall(BaseModel):
    """What the model may propose. Untrusted; no tenant, provider, host or query fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool: Annotated[str, Field(min_length=1, max_length=64)]
    resource_id: UUID
    arguments: Annotated[dict[str, Any], Field(max_length=16)] = Field(default_factory=dict)


class InvocationContext(DomainModel):
    """Server-side identity of the running investigation."""

    tenant_id: UUID
    investigation_id: UUID
    principal: Annotated[str, Field(min_length=1, max_length=128)]
    deadline: AwareDateTime
    budget: InvestigationBudget


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    call_id: UUID
    decision: PolicyDecision
    result: ConnectorResult | None


class ResourceResolver(Protocol):
    def resolve(self, tenant_id: UUID, resource_id: UUID) -> Resource | None: ...


class PolicyStore(Protocol):
    def policy_for(self, tenant_id: UUID) -> ToolPolicy | None: ...


class ConnectorRegistry:
    """Connectors are bound to one tenant's credentials; lookup is keyed by tenant and provider."""

    def __init__(self) -> None:
        self._connectors: dict[tuple[UUID, str], Connector] = {}

    def register(self, tenant_id: UUID, connector: Connector) -> None:
        key = (tenant_id, connector.provider)
        if key in self._connectors:
            raise ValueError("a connector is already registered for this tenant and provider")
        self._connectors[key] = connector

    def get(self, tenant_id: UUID, provider: str) -> Connector | None:
        return self._connectors.get((tenant_id, provider))


def _fingerprint(arguments: dict[str, Any]) -> str:
    canonical = json.dumps(arguments, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _clean(value: str) -> str:
    return redact(value).text


def sanitize_result(result: ConnectorResult) -> ConnectorResult:
    """Egress choke point (ADR 0020): every string a connector returns is masked before it reaches
    evidence, the model, logs or the API, whatever the connector did or forgot to do."""
    return result.model_copy(
        update={
            "source_ref": _clean(result.source_ref),
            "detail": None if result.detail is None else _clean(result.detail),
            "attributes": {_clean(k): _clean(v) for k, v in result.attributes.items()},
            "alerts": tuple(
                alert.model_copy(
                    update={"title": _clean(alert.title), "external_id": _clean(alert.external_id)}
                )
                for alert in result.alerts
            ),
            "log_lines": tuple(
                line.model_copy(update={"message": _clean(line.message)})
                for line in result.log_lines
            ),
        }
    )


class ToolBroker:
    def __init__(
        self,
        connectors: ConnectorRegistry,
        resources: ResourceResolver,
        policies: PolicyStore,
        audit: AuditSink,
        *,
        clock: Callable[[], datetime] = _utc_now,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        executor: Executor | None = None,
        quota: TenantQuota | None = None,
    ) -> None:
        self._connectors = connectors
        self._resources = resources
        self._policies = policies
        self._audit = audit
        self._clock = clock
        self._timeout = timeout_seconds
        self._executor = executor or ThreadPoolExecutor(
            max_workers=8, thread_name_prefix="luma-tool"
        )
        # Bounded: a long-running worker must not grow this forever. Evicting the oldest
        # investigation is safe because its deadline has long passed.
        self._calls: OrderedDict[tuple[UUID, UUID], int] = OrderedDict()
        self._lock = threading.Lock()
        self._quota = quota or TenantQuota()

    def calls_used(self, context: InvocationContext) -> int:
        with self._lock:
            return self._calls.get((context.tenant_id, context.investigation_id), 0)

    def _consume_budget(self, context: InvocationContext) -> bool:
        key = (context.tenant_id, context.investigation_id)
        with self._lock:
            used = self._calls.get(key, 0)
            if used >= context.budget.max_tool_calls:
                return False
            self._calls[key] = used + 1
            self._calls.move_to_end(key)
            while len(self._calls) > TRACKED_INVESTIGATIONS:
                self._calls.popitem(last=False)
            return True

    def invoke(self, context: InvocationContext, call: ToolCall) -> ToolOutcome:
        started = self._clock()
        call_id = uuid4()
        spec = TOOLS.get(call.tool)
        decision, resource, result = self._authorize_and_run(context, call, spec, started)

        self._audit.record(
            ToolAuditRecord(
                call_id=call_id,
                tenant_id=context.tenant_id,
                investigation_id=context.investigation_id,
                principal=context.principal,
                tool=call.tool[:64],
                tool_version=spec.version if spec else None,
                resource_id=resource.resource_id if resource else None,
                arguments_fingerprint=_fingerprint(call.arguments),
                allowed=decision.allowed,
                reason=decision.reason,
                policy_version=decision.policy_version,
                result_status=result.status.value if result else None,
                started_at=started,
                duration_ms=max(0, int((self._clock() - started).total_seconds() * 1000)),
            )
        )
        return ToolOutcome(call_id=call_id, decision=decision, result=result)

    def _authorize_and_run(
        self,
        context: InvocationContext,
        call: ToolCall,
        spec: ToolSpec | None,
        now: datetime,
    ) -> tuple[PolicyDecision, Resource | None, ConnectorResult | None]:
        if is_expired(context.deadline, now):
            return PolicyDecision.deny(DenyReason.INVESTIGATION_EXPIRED), None, None
        if not self._consume_budget(context):
            return PolicyDecision.deny(DenyReason.BUDGET_EXHAUSTED), None, None
        if not self._quota.try_acquire(context.tenant_id, now):
            return PolicyDecision.deny(DenyReason.TENANT_QUOTA_EXCEEDED), None, None
        if spec is None:
            return PolicyDecision.deny(DenyReason.UNKNOWN_TOOL), None, None
        try:
            arguments = spec.arguments.model_validate(call.arguments, strict=False)
        except ValidationError:
            return PolicyDecision.deny(DenyReason.INVALID_ARGUMENTS), None, None

        resource = self._resources.resolve(context.tenant_id, call.resource_id)
        if resource is None or resource.tenant_id != context.tenant_id:
            # Same answer for "absent" and "another tenant's": no IDOR oracle.
            return PolicyDecision.deny(DenyReason.RESOURCE_NOT_FOUND), None, None

        policy = self._policies.policy_for(context.tenant_id)
        if policy is None:
            return PolicyDecision.deny(DenyReason.NO_POLICY), resource, None
        decision = evaluate(
            policy,
            PolicyRequest(
                tenant_id=context.tenant_id,
                tool=spec.name,
                provider=resource.provider,
                environment=resource.environment,
                window_span=arguments.window_span(),
                now=now,
            ),
        )
        if not decision.allowed:
            return decision, resource, None

        connector = self._connectors.get(context.tenant_id, resource.provider)
        if connector is None:
            return PolicyDecision.deny(DenyReason.NO_CONNECTOR, policy.version), resource, None
        if spec.capability not in connector.capabilities():
            return decision, resource, unsupported(resource.provider, spec.capability, now)

        target = Target(provider=resource.provider, external_id=resource.external_id)
        result = self._execute(spec, connector, target, arguments, resource.provider)
        if result.status is ResultStatus.OK and not sensitivity_allowed(
            policy, result.sensitivity
        ):
            return (
                PolicyDecision.deny(DenyReason.SENSITIVITY_NOT_ALLOWED, policy.version),
                resource,
                None,
            )
        return decision, resource, result

    def _execute(
        self,
        spec: ToolSpec,
        connector: Connector,
        target: Target,
        arguments: ToolArguments,
        provider: str,
    ) -> ConnectorResult:
        future = self._executor.submit(spec.dispatch, connector, target, arguments)
        try:
            result = future.result(timeout=self._timeout)
        except FutureTimeout:
            future.cancel()
            return self._error(provider, spec, "connector timed out")
        except Exception:
            # Connector exceptions may contain hosts, credentials or payloads: never echo them.
            return self._error(provider, spec, "connector failed")

        if result.provider != provider or result.capability is not spec.capability:
            return self._error(provider, spec, "connector returned mismatched provenance")
        result = sanitize_result(result)
        if (
            len(result.points) > MAX_POINTS
            or len(result.alerts) > MAX_ITEMS
            or len(result.log_lines) > MAX_ITEMS
        ):
            result = result.model_copy(
                update={
                    "points": result.points[:MAX_POINTS],
                    "alerts": result.alerts[:MAX_ITEMS],
                    "log_lines": result.log_lines[:MAX_ITEMS],
                    "truncated": True,
                }
            )
        return result

    def _error(self, provider: str, spec: ToolSpec, detail: str) -> ConnectorResult:
        return ConnectorResult(
            status=ResultStatus.ERROR,
            capability=spec.capability,
            provider=provider,
            source_ref=f"{provider}:{spec.capability.value}",
            retrieved_at=self._clock(),
            detail=detail,
        )

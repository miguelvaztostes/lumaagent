"""Deterministic, deny-by-default tool authorization.

The model may propose a tool call; only this module, fed with server-side facts, can allow it.
"""

from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, model_validator

from luma.domain import Environment, Sensitivity
from luma.domain.base import AwareDateTime, DomainModel

SENSITIVITY_RANK = {
    Sensitivity.PUBLIC: 0,
    Sensitivity.INTERNAL: 1,
    Sensitivity.RESTRICTED: 2,
}


class DenyReason(StrEnum):
    INVESTIGATION_EXPIRED = "investigation_expired"
    BUDGET_EXHAUSTED = "budget_exhausted"
    UNKNOWN_TOOL = "unknown_tool"
    INVALID_ARGUMENTS = "invalid_arguments"
    RESOURCE_NOT_FOUND = "resource_not_found"
    NO_POLICY = "no_policy"
    TENANT_MISMATCH = "tenant_mismatch"
    TOOL_NOT_ALLOWED = "tool_not_allowed"
    PROVIDER_NOT_ALLOWED = "provider_not_allowed"
    ENVIRONMENT_NOT_ALLOWED = "environment_not_allowed"
    WINDOW_TOO_LARGE = "window_too_large"
    NO_CONNECTOR = "no_connector"
    SENSITIVITY_NOT_ALLOWED = "sensitivity_not_allowed"
    TENANT_QUOTA_EXCEEDED = "tenant_quota_exceeded"


class PolicyDecision(DomainModel):
    allowed: bool
    reason: DenyReason | None = None
    policy_version: Annotated[int, Field(ge=0)]

    @model_validator(mode="after")
    def reason_matches_outcome(self) -> Self:
        if self.allowed == (self.reason is not None):
            raise ValueError("an allowed decision has no reason; a denial must have one")
        return self

    @classmethod
    def allow(cls, policy_version: int) -> "PolicyDecision":
        return cls(allowed=True, policy_version=policy_version)

    @classmethod
    def deny(cls, reason: DenyReason, policy_version: int = 0) -> "PolicyDecision":
        return cls(allowed=False, reason=reason, policy_version=policy_version)


class ToolPolicy(DomainModel):
    """Per-tenant allowlists. Anything not listed is denied."""

    tenant_id: UUID
    version: Annotated[int, Field(ge=1)]
    allowed_tools: frozenset[str] = frozenset()
    allowed_providers: frozenset[str] = frozenset()
    allowed_environments: frozenset[Environment] = frozenset()
    max_window: timedelta = timedelta(hours=6)
    max_sensitivity: Sensitivity = Sensitivity.INTERNAL


class PolicyRequest(DomainModel):
    """Facts resolved by the server; none of them come from the model."""

    tenant_id: UUID
    tool: str
    provider: str
    environment: Environment
    window_span: timedelta | None = None
    now: AwareDateTime


def evaluate(policy: ToolPolicy, request: PolicyRequest) -> PolicyDecision:
    version = policy.version
    if policy.tenant_id != request.tenant_id:
        return PolicyDecision.deny(DenyReason.TENANT_MISMATCH, version)
    if request.tool not in policy.allowed_tools:
        return PolicyDecision.deny(DenyReason.TOOL_NOT_ALLOWED, version)
    if request.provider not in policy.allowed_providers:
        return PolicyDecision.deny(DenyReason.PROVIDER_NOT_ALLOWED, version)
    if request.environment not in policy.allowed_environments:
        return PolicyDecision.deny(DenyReason.ENVIRONMENT_NOT_ALLOWED, version)
    if request.window_span is not None and request.window_span > policy.max_window:
        return PolicyDecision.deny(DenyReason.WINDOW_TOO_LARGE, version)
    return PolicyDecision.allow(version)


def sensitivity_allowed(policy: ToolPolicy, sensitivity: Sensitivity) -> bool:
    return SENSITIVITY_RANK[sensitivity] <= SENSITIVITY_RANK[policy.max_sensitivity]


def is_expired(deadline: datetime, now: datetime) -> bool:
    return now >= deadline

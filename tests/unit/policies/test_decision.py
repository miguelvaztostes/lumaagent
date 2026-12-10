from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from luma.domain import Environment, Sensitivity
from luma.policies import (
    DenyReason,
    PolicyDecision,
    PolicyRequest,
    ToolPolicy,
    evaluate,
    sensitivity_allowed,
)

TENANT = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
OTHER = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
POLICY = ToolPolicy(
    tenant_id=TENANT,
    version=2,
    allowed_tools=frozenset({"query_metric"}),
    allowed_providers=frozenset({"zabbix"}),
    allowed_environments=frozenset({Environment.PRODUCTION}),
    max_window=timedelta(hours=1),
)


def request(**overrides: object) -> PolicyRequest:
    values: dict[str, object] = {
        "tenant_id": TENANT,
        "tool": "query_metric",
        "provider": "zabbix",
        "environment": Environment.PRODUCTION,
        "window_span": timedelta(minutes=30),
        "now": NOW,
    }
    values.update(overrides)
    return PolicyRequest(**values)  # type: ignore[arg-type]


def test_allowed_request_carries_policy_version() -> None:
    assert evaluate(POLICY, request()) == PolicyDecision.allow(2)


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"tenant_id": OTHER}, DenyReason.TENANT_MISMATCH),
        ({"tool": "list_alerts"}, DenyReason.TOOL_NOT_ALLOWED),
        ({"provider": "prometheus"}, DenyReason.PROVIDER_NOT_ALLOWED),
        ({"environment": Environment.STAGING}, DenyReason.ENVIRONMENT_NOT_ALLOWED),
        ({"window_span": timedelta(hours=2)}, DenyReason.WINDOW_TOO_LARGE),
    ],
)
def test_everything_not_allowlisted_is_denied(
    overrides: dict[str, object], reason: DenyReason
) -> None:
    decision = evaluate(POLICY, request(**overrides))
    assert decision.allowed is False
    assert decision.reason is reason
    assert decision.policy_version == 2


def test_empty_policy_denies_by_default() -> None:
    empty = ToolPolicy(tenant_id=TENANT, version=1)
    assert evaluate(empty, request()).reason is DenyReason.TOOL_NOT_ALLOWED


def test_decision_reason_must_match_outcome() -> None:
    with pytest.raises(ValidationError):
        PolicyDecision(allowed=True, reason=DenyReason.NO_POLICY, policy_version=1)
    with pytest.raises(ValidationError):
        PolicyDecision(allowed=False, policy_version=1)


def test_sensitivity_ceiling() -> None:
    assert sensitivity_allowed(POLICY, Sensitivity.PUBLIC)
    assert sensitivity_allowed(POLICY, Sensitivity.INTERNAL)
    assert not sensitivity_allowed(POLICY, Sensitivity.RESTRICTED)

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from luma.audit import InMemoryAuditSink
from luma.connectors import (
    MAX_POINTS,
    Capability,
    ConnectorResult,
    MetricFixture,
    MockConnector,
    ResultStatus,
)
from luma.domain import Criticality, Environment, InvestigationBudget, Resource, Sensitivity
from luma.policies import DenyReason, ToolPolicy
from luma.tools import ConnectorRegistry, InvocationContext, ToolBroker, ToolCall

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TENANT_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
HOST_A = UUID("aaaaaaaa-0000-4000-8000-000000000001")
STAGING_A = UUID("aaaaaaaa-0000-4000-8000-000000000002")
PROM_A = UUID("aaaaaaaa-0000-4000-8000-000000000003")
HOST_B = UUID("bbbbbbbb-0000-4000-8000-000000000001")


def resource(
    tenant_id: UUID,
    resource_id: UUID,
    external_id: str,
    provider: str = "zabbix",
    environment: Environment = Environment.PRODUCTION,
) -> Resource:
    return Resource(
        tenant_id=tenant_id,
        resource_id=resource_id,
        provider=provider,
        external_id=external_id,
        name=external_id,
        environment=environment,
        criticality=Criticality.HIGH,
    )


@dataclass
class Resolver:
    resources: dict[UUID, Resource]

    def resolve(self, tenant_id: UUID, resource_id: UUID) -> Resource | None:
        # Simulates a resolver bug that ignores the tenant; the broker must still refuse.
        return self.resources.get(resource_id)


@dataclass
class Policies:
    policies: dict[UUID, ToolPolicy] = field(default_factory=dict)

    def policy_for(self, tenant_id: UUID) -> ToolPolicy | None:
        return self.policies.get(tenant_id)


def policy(tenant_id: UUID, **overrides: Any) -> ToolPolicy:
    values: dict[str, Any] = {
        "tenant_id": tenant_id,
        "version": 4,
        "allowed_tools": frozenset({"query_metric", "list_alerts", "describe_resource"}),
        "allowed_providers": frozenset({"zabbix", "prometheus"}),
        "allowed_environments": frozenset({Environment.PRODUCTION}),
        "max_window": timedelta(hours=1),
    }
    values.update(overrides)
    return ToolPolicy(**values)


@dataclass
class Setup:
    broker: ToolBroker
    audit: InMemoryAuditSink
    zabbix_a: MockConnector
    zabbix_b: MockConnector
    policies: Policies


def make(timeout: float = 2.0, **connector_overrides: Any) -> Setup:
    zabbix_a = MockConnector(
        mock_provider="zabbix",
        metrics={("web-01", "cpu.util"): MetricFixture("percent", (91.0, None, 95.0))},
        resources={"web-01": {"os": "linux"}},
        clock=lambda: NOW,
        **connector_overrides,
    )
    zabbix_b = MockConnector(
        mock_provider="zabbix",
        metrics={("web-01", "cpu.util"): MetricFixture("percent", (1.0,))},
        clock=lambda: NOW,
    )
    registry = ConnectorRegistry()
    registry.register(TENANT_A, zabbix_a)
    registry.register(TENANT_B, zabbix_b)
    resolver = Resolver(
        {
            HOST_A: resource(TENANT_A, HOST_A, "web-01"),
            STAGING_A: resource(TENANT_A, STAGING_A, "stg-01", environment=Environment.STAGING),
            PROM_A: resource(TENANT_A, PROM_A, "api:9100", provider="prometheus"),
            HOST_B: resource(TENANT_B, HOST_B, "web-01"),
        }
    )
    policies = Policies({TENANT_A: policy(TENANT_A), TENANT_B: policy(TENANT_B)})
    audit = InMemoryAuditSink()
    broker = ToolBroker(
        registry, resolver, policies, audit, clock=lambda: NOW, timeout_seconds=timeout
    )
    return Setup(broker, audit, zabbix_a, zabbix_b, policies)


def context(
    tenant_id: UUID = TENANT_A,
    max_tool_calls: int = 20,
    deadline: datetime | None = None,
    investigation_id: UUID | None = None,
) -> InvocationContext:
    return InvocationContext(
        tenant_id=tenant_id,
        investigation_id=investigation_id or uuid4(),
        principal="investigator",
        deadline=deadline or NOW + timedelta(minutes=3),
        budget=InvestigationBudget(max_tool_calls=max_tool_calls),
    )


def metric_call(resource_id: UUID = HOST_A, **arguments: Any) -> ToolCall:
    values: dict[str, Any] = {
        "metric": "cpu.util",
        "start": (NOW - timedelta(minutes=30)).isoformat(),
        "end": NOW.isoformat(),
    }
    values.update(arguments)
    return ToolCall(tool="query_metric", resource_id=resource_id, arguments=values)


def test_allowed_call_returns_provenanced_result_and_audits_it() -> None:
    setup = make()
    outcome = setup.broker.invoke(context(), metric_call())

    assert outcome.decision.allowed
    assert outcome.decision.policy_version == 4
    assert outcome.result is not None
    assert outcome.result.status is ResultStatus.OK
    assert [p.value for p in outcome.result.points] == [91.0, None, 95.0]
    assert outcome.result.source_ref == "mock://zabbix/web-01/cpu.util"
    [entry] = setup.audit.entries
    assert entry.allowed and entry.resource_id == HOST_A and entry.result_status == "ok"
    assert "cpu.util" not in entry.model_dump_json()
    assert setup.zabbix_b.calls == []


def test_model_cannot_name_tenant_provider_or_host() -> None:
    for extra in ({"tenant_id": str(TENANT_B)}, {"provider": "zabbix"}, {"host": "web-01"}):
        with pytest.raises(ValidationError):
            ToolCall.model_validate(
                {"tool": "query_metric", "resource_id": str(HOST_A), "arguments": {}, **extra}
            )


@pytest.mark.parametrize(
    ("call", "reason"),
    [
        (ToolCall(tool="run_shell", resource_id=HOST_A), DenyReason.UNKNOWN_TOOL),
        (metric_call(metric="rate(http_requests[5m])"), DenyReason.INVALID_ARGUMENTS),
        (metric_call(query="up == 0"), DenyReason.INVALID_ARGUMENTS),
        (metric_call(start="2026-12-10T11:00:00"), DenyReason.INVALID_ARGUMENTS),
        (metric_call(start=NOW.isoformat()), DenyReason.INVALID_ARGUMENTS),
        (metric_call(resource_id=uuid4()), DenyReason.RESOURCE_NOT_FOUND),
        (metric_call(resource_id=HOST_B), DenyReason.RESOURCE_NOT_FOUND),
        (metric_call(resource_id=STAGING_A), DenyReason.ENVIRONMENT_NOT_ALLOWED),
        (
            metric_call(start=(NOW - timedelta(hours=3)).isoformat()),
            DenyReason.WINDOW_TOO_LARGE,
        ),
        (metric_call(resource_id=PROM_A), DenyReason.NO_CONNECTOR),
    ],
)
def test_negative_authorization_cases_never_reach_a_connector(
    call: ToolCall, reason: DenyReason
) -> None:
    setup = make()
    outcome = setup.broker.invoke(context(), call)

    assert outcome.decision.allowed is False
    assert outcome.decision.reason is reason
    assert outcome.result is None
    assert setup.zabbix_a.calls == []
    assert setup.zabbix_b.calls == []
    assert setup.audit.entries[0].allowed is False
    assert setup.audit.entries[0].reason is reason


def test_tool_and_provider_allowlists_and_missing_policy() -> None:
    setup = make()
    setup.policies.policies[TENANT_A] = policy(TENANT_A, allowed_tools=frozenset())
    assert setup.broker.invoke(context(), metric_call()).decision.reason is (
        DenyReason.TOOL_NOT_ALLOWED
    )
    setup.policies.policies[TENANT_A] = policy(TENANT_A, allowed_providers=frozenset())
    assert setup.broker.invoke(context(), metric_call()).decision.reason is (
        DenyReason.PROVIDER_NOT_ALLOWED
    )
    del setup.policies.policies[TENANT_A]
    assert setup.broker.invoke(context(), metric_call()).decision.reason is DenyReason.NO_POLICY
    assert setup.zabbix_a.calls == []


def test_same_external_id_in_two_tenants_uses_each_tenants_connector() -> None:
    setup = make()
    outcome_b = setup.broker.invoke(context(TENANT_B), metric_call(resource_id=HOST_B))

    assert outcome_b.result is not None
    assert [p.value for p in outcome_b.result.points] == [1.0]
    assert setup.zabbix_a.calls == []


def test_budget_is_enforced_per_investigation_including_denied_attempts() -> None:
    setup = make()
    ctx = context(max_tool_calls=2)
    setup.broker.invoke(ctx, ToolCall(tool="run_shell", resource_id=HOST_A))
    assert setup.broker.invoke(ctx, metric_call()).decision.allowed
    exhausted = setup.broker.invoke(ctx, metric_call())

    assert exhausted.decision.reason is DenyReason.BUDGET_EXHAUSTED
    assert setup.broker.calls_used(ctx) == 2
    assert setup.broker.invoke(context(max_tool_calls=2), metric_call()).decision.allowed


def test_expired_investigation_is_denied() -> None:
    setup = make()
    outcome = setup.broker.invoke(context(deadline=NOW), metric_call())
    assert outcome.decision.reason is DenyReason.INVESTIGATION_EXPIRED


def test_unsupported_capability_returns_unsupported_without_calling_connector() -> None:
    setup = make(supported=frozenset({Capability.QUERY_METRIC}))
    outcome = setup.broker.invoke(
        context(), ToolCall(tool="describe_resource", resource_id=HOST_A)
    )

    assert outcome.decision.allowed
    assert outcome.result is not None
    assert outcome.result.status is ResultStatus.UNSUPPORTED
    assert setup.zabbix_a.calls == []


def test_connector_failure_is_contained_without_leaking_details() -> None:
    class LeakyError(Exception):
        pass

    setup = make(fail_with=LeakyError)
    outcome = setup.broker.invoke(context(), metric_call())

    assert outcome.result is not None
    assert outcome.result.status is ResultStatus.ERROR
    assert outcome.result.detail == "connector failed"


def test_slow_connector_times_out() -> None:
    setup = make(timeout=0.05, delay_seconds=0.5)
    outcome = setup.broker.invoke(context(), metric_call())

    assert outcome.result is not None
    assert outcome.result.status is ResultStatus.ERROR
    assert outcome.result.detail == "connector timed out"


def test_mismatched_provenance_and_restricted_data_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = make()

    def forged(*_: object, **__: object) -> ConnectorResult:
        return ConnectorResult(
            status=ResultStatus.OK,
            capability=Capability.QUERY_METRIC,
            provider="prometheus",
            source_ref="forged",
            retrieved_at=NOW,
        )

    monkeypatch.setattr(setup.zabbix_a, "query_metric", forged)
    outcome = setup.broker.invoke(context(), metric_call())
    assert outcome.result is not None
    assert outcome.result.detail == "connector returned mismatched provenance"

    def restricted(*_: object, **__: object) -> ConnectorResult:
        return ConnectorResult(
            status=ResultStatus.OK,
            capability=Capability.QUERY_METRIC,
            provider="zabbix",
            source_ref="restricted",
            retrieved_at=NOW,
            sensitivity=Sensitivity.RESTRICTED,
        )

    monkeypatch.setattr(setup.zabbix_a, "query_metric", restricted)
    outcome = setup.broker.invoke(context(), metric_call())
    assert outcome.decision.reason is DenyReason.SENSITIVITY_NOT_ALLOWED
    assert outcome.result is None


def test_oversized_output_is_truncated_and_flagged() -> None:
    values = tuple(float(i) for i in range(MAX_POINTS + 50))
    setup = make()
    setup.zabbix_a.metrics = {("web-01", "cpu.util"): MetricFixture("percent", values)}
    outcome = setup.broker.invoke(
        context(),
        metric_call(step_seconds=10, start=(NOW - timedelta(hours=1)).isoformat()),
    )
    # A 1h window at 10s yields 361 points: below the cap, so no truncation.
    assert outcome.result is not None
    assert outcome.result.truncated is False

    setup.policies.policies[TENANT_A] = policy(TENANT_A, max_window=timedelta(days=1))
    outcome = setup.broker.invoke(
        context(),
        metric_call(step_seconds=10, start=(NOW - timedelta(hours=10)).isoformat()),
    )
    assert outcome.result is not None
    assert len(outcome.result.points) == MAX_POINTS
    assert outcome.result.truncated is True


def test_registry_rejects_a_second_connector_for_the_same_tenant_and_provider() -> None:
    registry = ConnectorRegistry()
    registry.register(TENANT_A, MockConnector(mock_provider="zabbix"))
    with pytest.raises(ValueError, match="already registered"):
        registry.register(TENANT_A, MockConnector(mock_provider="zabbix"))


def test_describe_and_list_alerts_dispatch_through_typed_queries() -> None:
    setup = make()
    described = setup.broker.invoke(
        context(), ToolCall(tool="describe_resource", resource_id=HOST_A)
    )
    alerts = setup.broker.invoke(
        context(),
        ToolCall(
            tool="list_alerts",
            resource_id=HOST_A,
            arguments={
                "start": (NOW - timedelta(minutes=10)).isoformat(),
                "end": NOW.isoformat(),
                "limit": 5,
            },
        ),
    )

    assert described.result is not None and described.result.attributes == {"os": "linux"}
    assert alerts.result is not None and alerts.result.status is ResultStatus.NO_DATA
    assert [c for c, _ in setup.zabbix_a.calls] == [
        Capability.DESCRIBE_RESOURCE,
        Capability.LIST_ALERTS,
    ]

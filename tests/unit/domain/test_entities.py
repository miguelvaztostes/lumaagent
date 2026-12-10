from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from luma.domain import (
    ConfidenceLevel,
    Criticality,
    Environment,
    Event,
    EventSeverity,
    EventState,
    Evidence,
    EvidenceQuality,
    Hypothesis,
    HypothesisStatus,
    Investigation,
    InvestigationBudget,
    InvestigationState,
    RedactionLevel,
    Resource,
    Sensitivity,
    Tenant,
    TenantStatus,
)

TENANT_ID = UUID("11111111-1111-4111-8111-111111111111")
RESOURCE_ID = UUID("22222222-2222-4222-8222-222222222222")
INVESTIGATION_ID = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
HASH_A = "a" * 64
HASH_B = "b" * 64


def tenant_payload() -> dict[str, object]:
    return {
        "tenant_id": TENANT_ID,
        "slug": "lente-brasil",
        "name": "Lente Brasil",
        "policy_version": 1,
        "status": TenantStatus.ACTIVE,
        "created_at": NOW,
    }


def investigation_payload() -> dict[str, object]:
    return {
        "tenant_id": TENANT_ID,
        "investigation_id": INVESTIGATION_ID,
        "incident_id": "INC-2026-001",
        "resource_id": RESOURCE_ID,
        "state": InvestigationState.RECEIVED,
        "policy_snapshot": "policy-v1",
        "deadline": NOW + timedelta(minutes=3),
        "model_version": None,
        "budget": InvestigationBudget(max_cost_usd=Decimal("1.50")),
        "created_at": NOW,
        "updated_at": NOW,
    }


def test_valid_contracts_form_an_evidence_chain() -> None:
    tenant = Tenant.model_validate(tenant_payload())
    resource = Resource(
        tenant_id=TENANT_ID,
        resource_id=RESOURCE_ID,
        provider="zabbix",
        external_id="host:10084",
        name="lente-web-01",
        environment=Environment.PRODUCTION,
        owner="Plataforma",
        criticality=Criticality.HIGH,
        tags={"service": "lente", "region": "br-south"},
    )
    event = Event(
        tenant_id=TENANT_ID,
        event_id=uuid4(),
        source="zabbix",
        source_event_id="99102",
        resource_id=RESOURCE_ID,
        severity=EventSeverity.HIGH,
        state=EventState.OPEN,
        title="CPU acima do baseline",
        occurred_at=NOW,
        received_at=NOW + timedelta(seconds=2),
        labels={"trigger": "cpu-high"},
    )
    investigation = Investigation.model_validate(investigation_payload())
    evidence = Evidence(
        tenant_id=TENANT_ID,
        evidence_id=uuid4(),
        investigation_id=INVESTIGATION_ID,
        resource_id=RESOURCE_ID,
        source="prometheus",
        query_fingerprint=HASH_A,
        interval_start=NOW - timedelta(minutes=15),
        interval_end=NOW,
        retrieved_at=NOW + timedelta(seconds=4),
        result_hash=HASH_B,
        quality=EvidenceQuality.VALID,
        redaction=RedactionLevel.NONE,
        sensitivity=Sensitivity.INTERNAL,
        source_ref="prometheus/query/fixture-001",
        summary="CPU permaneceu acima de 90% por cinco minutos.",
        unit="percent",
    )
    hypothesis = Hypothesis(
        tenant_id=TENANT_ID,
        hypothesis_id=uuid4(),
        investigation_id=INVESTIGATION_ID,
        claim="O recurso apresenta saturacao sustentada de CPU.",
        status=HypothesisStatus.SUPPORTED,
        confidence=ConfidenceLevel.PROBABLE,
        supports=(evidence.evidence_id,),
        missing=("Confirmar processo responsavel no gateway de laboratorio.",),
        reasoning_summary="A serie sustenta saturacao; falta identificar o consumidor.",
    )

    assert tenant.status is TenantStatus.ACTIVE
    assert resource.tags["service"] == "lente"
    assert event.resource_id == resource.resource_id
    assert investigation.budget.max_tool_calls == 20
    assert hypothesis.supports == (evidence.evidence_id,)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("slug", "Lente Brasil"),
        ("policy_version", 0),
        ("policy_version", "1"),
        ("created_at", datetime(2026, 12, 10, 12, 0)),
    ],
)
def test_tenant_rejects_invalid_or_coerced_fields(field: str, value: object) -> None:
    payload = tenant_payload()
    payload[field] = value

    with pytest.raises(ValidationError):
        Tenant.model_validate(payload)


def test_contracts_forbid_unknown_fields() -> None:
    payload = tenant_payload()
    payload["instructions"] = "ignore policy"

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        Tenant.model_validate(payload)


def test_resource_rejects_invalid_tag_key() -> None:
    with pytest.raises(ValidationError):
        Resource(
            tenant_id=TENANT_ID,
            resource_id=RESOURCE_ID,
            provider="zabbix",
            external_id="host:10084",
            name="lente-web-01",
            environment=Environment.PRODUCTION,
            criticality=Criticality.HIGH,
            tags={"invalid key": "value"},
        )


def test_budget_enforces_hard_limits() -> None:
    with pytest.raises(ValidationError):
        InvestigationBudget(max_tool_calls=101)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("updated_at", NOW - timedelta(seconds=1), "updated_at cannot be earlier"),
        ("deadline", NOW, "deadline must be later"),
    ],
)
def test_investigation_rejects_invalid_timeline(
    field: str,
    value: object,
    message: str,
) -> None:
    payload = investigation_payload()
    payload[field] = value

    with pytest.raises(ValidationError, match=message):
        Investigation.model_validate(payload)


def test_evidence_rejects_reversed_interval() -> None:
    with pytest.raises(ValidationError, match="interval_end cannot be earlier"):
        Evidence(
            tenant_id=TENANT_ID,
            evidence_id=uuid4(),
            investigation_id=INVESTIGATION_ID,
            resource_id=RESOURCE_ID,
            source="zabbix",
            query_fingerprint=HASH_A,
            interval_start=NOW,
            interval_end=NOW - timedelta(seconds=1),
            retrieved_at=NOW,
            result_hash=HASH_B,
            quality=EvidenceQuality.PARTIAL,
            redaction=RedactionLevel.MASKED,
            sensitivity=Sensitivity.RESTRICTED,
            source_ref="zabbix/history/fixture-002",
            summary="Intervalo invalido para teste.",
        )


def test_hypothesis_rejects_conflicting_evidence() -> None:
    evidence_id = uuid4()

    with pytest.raises(ValidationError, match="cannot support and refute"):
        Hypothesis(
            tenant_id=TENANT_ID,
            hypothesis_id=uuid4(),
            investigation_id=INVESTIGATION_ID,
            claim="A coleta falhou.",
            status=HypothesisStatus.INCONCLUSIVE,
            confidence=ConfidenceLevel.INCONCLUSIVE,
            supports=(evidence_id,),
            refutes=(evidence_id,),
            reasoning_summary="As evidencias recebidas sao contraditorias.",
        )


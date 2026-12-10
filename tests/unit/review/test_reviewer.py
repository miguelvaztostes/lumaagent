from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from luma.connectors import Capability, ConnectorResult, DataPoint, ResultStatus
from luma.domain import (
    ConfidenceLevel,
    Criticality,
    Environment,
    Evidence,
    Hypothesis,
    HypothesisStatus,
    Investigation,
    InvestigationBudget,
    InvestigationState,
    Resource,
)
from luma.evidence import EvidenceEngine
from luma.investigation import InMemoryInvestigationStore
from luma.review import FindingCode, Reviewer, Severity, expected_confidence, numbers_in

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TENANT_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
ENGINE = EvidenceEngine(clock=lambda: NOW)


def resource(tenant_id: UUID = TENANT_A) -> Resource:
    return Resource(
        tenant_id=tenant_id,
        resource_id=uuid4(),
        provider="zabbix",
        external_id="web-01",
        name="web-01",
        environment=Environment.PRODUCTION,
        criticality=Criticality.HIGH,
    )


def investigation(tenant_id: UUID = TENANT_A) -> Investigation:
    return Investigation(
        tenant_id=tenant_id,
        investigation_id=uuid4(),
        resource_id=uuid4(),
        state=InvestigationState.REVIEWING,
        policy_snapshot="p1",
        deadline=NOW + timedelta(minutes=3),
        budget=InvestigationBudget(),
        created_at=NOW - timedelta(minutes=1),
        updated_at=NOW,
    )


def metric(
    inv: Investigation,
    values: Sequence[float | None],
    *,
    label: str = "cpu.util",
    retrieved_at: datetime = NOW,
) -> Evidence:
    start = NOW - timedelta(minutes=len(values))
    result = ConnectorResult(
        status=ResultStatus.OK,
        capability=Capability.QUERY_METRIC,
        provider="zabbix",
        source_ref=f"zabbix:web-01/{label}",
        retrieved_at=retrieved_at,
        unit="percent",
        points=tuple(
            DataPoint(at=start + timedelta(minutes=i), value=v) for i, v in enumerate(values)
        ),
    )
    return ENGINE.build(
        tenant_id=inv.tenant_id,
        investigation_id=inv.investigation_id,
        resource=resource(inv.tenant_id),
        tool="query_metric",
        tool_version=1,
        arguments={"metric": label},
        result=result,
        window=(start, NOW),
        label=label,
    )


def hypothesis(
    inv: Investigation,
    *,
    status: HypothesisStatus = HypothesisStatus.SUPPORTED,
    confidence: ConfidenceLevel = ConfidenceLevel.PROBABLE,
    supports: tuple[UUID, ...] = (),
    refutes: tuple[UUID, ...] = (),
    claim: str = "Saturacao de CPU em web-01",
    summary: str = "CPU e load altos na mesma janela",
) -> Hypothesis:
    return Hypothesis(
        tenant_id=inv.tenant_id,
        hypothesis_id=uuid4(),
        investigation_id=inv.investigation_id,
        claim=claim,
        status=status,
        confidence=confidence,
        supports=supports,
        refutes=refutes,
        reasoning_summary=summary,
    )


def setup(*evidence: Evidence) -> tuple[Reviewer, InMemoryInvestigationStore]:
    store = InMemoryInvestigationStore()
    for item in evidence:
        store.record_evidence(item)
    return Reviewer(store), store


def codes(review: object) -> set[FindingCode]:
    return {f.code for f in review.findings}  # type: ignore[attr-defined]


HIGH = [92.0, 94.0, 96.0, 94.0, 95.0]


def test_well_supported_conclusion_is_approved_unchanged() -> None:
    inv = investigation()
    cpu, load = metric(inv, HIGH), metric(inv, HIGH, label="cpu.load")
    reviewer, _ = setup(cpu, load)
    h = hypothesis(
        inv,
        supports=(cpu.evidence_id, load.evidence_id),
        summary="Media de 94.2% e pico de 96% na janela",
    )
    review = reviewer.review(inv, [h], InvestigationState.COMPLETED, now=NOW)
    assert review.approved
    assert review.state is InvestigationState.COMPLETED
    assert review.hypotheses == (h,)


def test_nonexistent_evidence_is_blocked_and_conclusion_downgraded() -> None:
    inv = investigation()
    cpu = metric(inv, HIGH)
    reviewer, _ = setup(cpu)
    ghost = uuid4()
    h = hypothesis(inv, supports=(cpu.evidence_id, ghost), confidence=ConfidenceLevel.POSSIBLE)
    review = reviewer.review(inv, [h], InvestigationState.COMPLETED, now=NOW)

    assert not review.approved
    assert review.state is InvestigationState.INCONCLUSIVE
    (checked,) = review.hypotheses
    assert checked.status is HypothesisStatus.INCONCLUSIVE
    assert checked.confidence is ConfidenceLevel.INCONCLUSIVE
    assert ghost not in checked.supports
    assert {FindingCode.EVIDENCE_NOT_FOUND, FindingCode.STATE_INCONSISTENT} <= codes(review)
    assert any(f.evidence_id == ghost for f in review.blocking)


def test_evidence_of_another_investigation_or_tenant_is_not_found() -> None:
    inv = investigation()
    other_inv = investigation()
    other_tenant = investigation(TENANT_B)
    foreign = metric(other_inv, HIGH)
    cross = metric(other_tenant, HIGH)
    reviewer, _ = setup(foreign, cross)
    h = hypothesis(
        inv,
        supports=(foreign.evidence_id, cross.evidence_id),
        confidence=ConfidenceLevel.POSSIBLE,
    )
    review = reviewer.review(inv, [h], InvestigationState.COMPLETED, now=NOW)
    assert not review.approved
    assert [f.code for f in review.blocking].count(FindingCode.EVIDENCE_NOT_FOUND) == 2


def test_hypothesis_from_another_investigation_is_blocked() -> None:
    inv = investigation()
    cpu = metric(inv, HIGH)
    reviewer, _ = setup(cpu)
    stranger = hypothesis(
        investigation(),
        supports=(),
        status=HypothesisStatus.INCONCLUSIVE,
        confidence=ConfidenceLevel.INCONCLUSIVE,
    )
    review = reviewer.review(inv, [stranger], InvestigationState.INCONCLUSIVE, now=NOW)
    assert FindingCode.EVIDENCE_OUT_OF_SCOPE in codes(review)


def test_impossible_timestamps_are_blocked() -> None:
    inv = investigation()
    future = metric(inv, HIGH, retrieved_at=NOW + timedelta(hours=1))
    reviewer, _ = setup(future)
    h = hypothesis(inv, supports=(future.evidence_id,), confidence=ConfidenceLevel.POSSIBLE)
    review = reviewer.review(inv, [h], InvestigationState.COMPLETED, now=NOW)
    assert FindingCode.EVIDENCE_TIMESTAMP in codes(review)
    assert review.state is InvestigationState.INCONCLUSIVE


@pytest.mark.parametrize(
    ("text", "approved"),
    [
        ("CPU media 94.2% nos ultimos 5 min", True),
        ("CPU chegou a 99% em web-01", False),
        ("latencia de 350 ms", False),
    ],
)
def test_numbers_must_come_from_cited_evidence(text: str, approved: bool) -> None:
    inv = investigation()
    cpu = metric(inv, HIGH)
    reviewer, _ = setup(cpu)
    h = hypothesis(
        inv, supports=(cpu.evidence_id,), confidence=ConfidenceLevel.POSSIBLE, summary=text
    )
    review = reviewer.review(inv, [h], InvestigationState.COMPLETED, now=NOW)
    assert review.approved is approved
    if not approved:
        assert FindingCode.UNSUPPORTED_NUMBER in codes(review)


def test_confidence_cannot_be_inflated() -> None:
    inv = investigation()
    cpu = metric(inv, HIGH)
    reviewer, _ = setup(cpu)
    h = hypothesis(inv, supports=(cpu.evidence_id,), confidence=ConfidenceLevel.CONFIRMED)
    review = reviewer.review(inv, [h], InvestigationState.COMPLETED, now=NOW)
    assert not review.approved
    assert review.hypotheses[0].confidence is ConfidenceLevel.POSSIBLE
    assert review.state is InvestigationState.COMPLETED


def test_support_needs_usable_evidence_and_refute_needs_evidence() -> None:
    inv = investigation()
    empty = metric(inv, [None, None, None])
    reviewer, _ = setup(empty)
    supported = hypothesis(inv, supports=(empty.evidence_id,), confidence=ConfidenceLevel.POSSIBLE)
    refuted = hypothesis(
        inv, status=HypothesisStatus.REFUTED, confidence=ConfidenceLevel.INCONCLUSIVE
    )
    review = reviewer.review(inv, [supported, refuted], InvestigationState.COMPLETED, now=NOW)
    assert {
        FindingCode.SUPPORT_WITHOUT_USABLE_EVIDENCE,
        FindingCode.REFUTE_WITHOUT_EVIDENCE,
    } <= codes(review)
    assert all(h.status is HypothesisStatus.INCONCLUSIVE for h in review.hypotheses)


def test_conflicts_and_staleness_are_warnings_shown_with_the_result() -> None:
    inv = investigation()
    stale = metric(
        inv,
        [95.0, 96.0, 94.0, 95.0, 96.0, None, None, None, None, None, None, None, None, None, None],
    )
    counter = metric(inv, [10.0, 11.0, 12.0, 10.0, 11.0], label="cpu.steal")
    reviewer, _ = setup(stale, counter)
    h = hypothesis(
        inv,
        supports=(stale.evidence_id,),
        refutes=(counter.evidence_id,),
        confidence=ConfidenceLevel.POSSIBLE,
    )
    review = reviewer.review(inv, [h], InvestigationState.COMPLETED, now=NOW)
    warnings = {f.code for f in review.findings if f.severity is Severity.WARN}
    assert FindingCode.CONFLICTING_EVIDENCE in warnings
    assert review.approved
    assert review.state is InvestigationState.COMPLETED


def test_escalation_and_terminal_states_are_preserved() -> None:
    inv = investigation()
    reviewer, _ = setup()
    assert reviewer.review(inv, [], InvestigationState.ESCALATED, now=NOW).state is (
        InvestigationState.ESCALATED
    )
    assert reviewer.review(inv, [], InvestigationState.CANCELLED, now=NOW).state is (
        InvestigationState.CANCELLED
    )


def test_two_supported_hypotheses_escalate() -> None:
    inv = investigation()
    a, b = metric(inv, HIGH), metric(inv, HIGH, label="cpu.load")
    reviewer, _ = setup(a, b)
    hs = [
        hypothesis(inv, supports=(a.evidence_id,), confidence=ConfidenceLevel.POSSIBLE),
        hypothesis(inv, supports=(b.evidence_id,), confidence=ConfidenceLevel.POSSIBLE),
    ]
    review = reviewer.review(inv, hs, InvestigationState.COMPLETED, now=NOW)
    assert review.state is InvestigationState.ESCALATED


def test_helpers() -> None:
    assert numbers_in("p95 de 96,5% em web-01 nas ultimas 24 h") == [96.5]
    assert expected_confidence(HypothesisStatus.REFUTED, [], []) is ConfidenceLevel.INCONCLUSIVE

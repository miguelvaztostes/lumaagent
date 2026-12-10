from datetime import UTC, datetime, timedelta
from uuid import uuid4

from luma.domain.enums import InvestigationState
from luma.postmortem import IncidentRecord, generate, inline
from luma.postmortem.generator import actor
from luma.workspace.service import (
    EvidenceView,
    Feedback,
    HypothesisView,
    InvestigationDetail,
    InvestigationSummary,
    Outcome,
    TimelineEntry,
    TimelineKind,
    Verdict,
)

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def record(
    *,
    hypotheses: tuple[HypothesisView, ...] = (),
    feedback: tuple[Feedback, ...] = (),
    timeline: int = 3,
    evidence: bool = True,
) -> IncidentRecord:
    inv = uuid4()
    ev = EvidenceView(
        evidence_id=uuid4(),
        source="zabbix",
        source_ref="item:1",
        quality="valid",
        redaction="none",
        interval_start=T0,
        interval_end=T0 + timedelta(minutes=5),
        retrieved_at=T0,
        summary="cpu media 97%",
        unit="%",
    )
    detail = InvestigationDetail(
        summary=InvestigationSummary(
            investigation_id=inv,
            resource_id=uuid4(),
            resource_name="web-01",
            state=InvestigationState.COMPLETED,
            incident_id=None,
            created_at=T0,
            updated_at=T0,
        ),
        deadline=T0,
        model_version=None,
        budget={},
        rounds_used=1,
        tool_calls_used=1,
        stop_reason=None,
        gaps=("sem logs",),
        limitations=(),
        hypotheses=hypotheses,
        feedback=feedback,
        can_cancel=False,
        can_give_feedback=True,
    )
    entries = [
        TimelineEntry(at=T0, kind=TimelineKind.EVENT, title="high: CPU", actor="zabbix"),
        *[
            TimelineEntry(
                at=T0 + timedelta(minutes=i),
                kind=TimelineKind.STATE,
                title="investigating",
                actor="maria.silva",
            )
            for i in range(1, timeline - 1)
        ],
        TimelineEntry(
            at=T0 + timedelta(minutes=150), kind=TimelineKind.STATE, title="completed", actor="luma"
        ),
    ]
    return IncidentRecord(detail, tuple(entries), (ev,) if evidence else ())


def fb(verdict: Verdict, outcome: Outcome, cause: str | None = None) -> Feedback:
    return Feedback(
        feedback_id=uuid4(),
        investigation_id=uuid4(),
        author="joao@cliente",
        verdict=verdict,
        outcome=outcome,
        actual_cause=cause,
        action_taken="reiniciou o servico",
        created_at=T0,
    )


def test_inline_flattens_and_escapes_untrusted_text() -> None:
    assert inline("a\n\n# titulo <b>[x](y)") == r"a \# titulo \<b\>\[x\](y)"
    assert inline(None) == ""
    assert inline("x" * 500).endswith("…") and len(inline("x" * 500)) == 300


def test_people_become_roles() -> None:
    assert actor("zabbix") == "zabbix" and actor("luma:worker") == "luma:worker"
    assert actor("maria.silva") == "responder" and actor(None) == "-"


def test_without_cause_is_inconclusive_and_people_are_hidden() -> None:
    pm, updates = generate(record())
    assert "**INCONCLUSIVO**" in pm.content and "Causa raiz desconhecida" in pm.gaps
    assert "maria" not in pm.content and "(responder)" in pm.content
    assert "2 h 30 min" in pm.content and "nao e a duracao do incidente" in pm.content
    assert "Sem feedback do time sobre a investigacao" in pm.gaps
    assert "## 2. Mitigado" not in updates.content


def test_supported_hypothesis_is_listed_but_not_promoted_to_cause() -> None:
    h = HypothesisView(
        hypothesis_id=uuid4(),
        claim="Saturacao de CPU",
        status="supported",
        confidence="probable",
        supports=(),
        refutes=(),
        missing=(),
        summary="",
    )
    pm, _ = generate(record(hypotheses=(h,), evidence=False))
    assert (
        "Hipoteses sustentadas" in pm.content and "Causa raiz nao confirmada pelo time" in pm.gaps
    )
    assert "| Saturacao de CPU | supported | probable | - | - |" in pm.content
    assert "Nenhuma evidencia coletada" in pm.content


def test_confirmed_cause_and_outcomes_drive_updates() -> None:
    pm, updates = generate(
        record(feedback=(fb(Verdict.CONFIRMED, Outcome.MITIGATED, "disco cheio"),), timeline=70)
    )
    assert "disco cheio" in pm.content and "joao" not in pm.content
    assert "entradas omitidas" in pm.content
    assert "## 2. Mitigado" in updates.content and "## 3. Resolvido" not in updates.content
    _, resolved = generate(record(feedback=(fb(Verdict.INCORRECT, Outcome.RESOLVED),)))
    assert "## 3. Resolvido" in resolved.content

from typing import Any

import pytest
from investigation_support import (
    HIGH_CPU,
    HOST_A,
    HOST_B,
    NOW,
    TENANT_B,
    assessment,
    harness,
    ids_where,
    plan,
    query,
)

from luma.connectors import Capability
from luma.domain import ConfidenceLevel, HypothesisStatus, InvestigationState
from luma.investigation import ASSESS_INSTRUCTIONS_ID, PLAN_INSTRUCTIONS_ID, StopReason
from luma.models import ModelOutputInvalid, ModelRequest

CPU_PLAN = plan(
    ("Saturacao de CPU por carga de trabalho", "cause", query("query_metric", metric="cpu.load")),
    ("Falha de monitoramento do agente", "monitoring_failure", query("list_alerts")),
)


def cpu_assessment(request: ModelRequest) -> dict[str, Any]:
    cpu = ids_where(request, "cpu.util")
    load = ids_where(request, "cpu.load")
    return {
        "assessments": [
            assessment(0, "supported", supports=cpu + load),
            assessment(1, "refuted", refutes=cpu),
        ],
        "next_queries": [],
        "finished": True,
    }


def test_cpu_case_end_to_end_completes_with_backend_confidence() -> None:
    h = harness([CPU_PLAN, cpu_assessment])
    report = h.run()

    assert report.state is InvestigationState.COMPLETED
    assert report.stop_reason == StopReason.FINISHED
    cause, monitoring = report.hypotheses
    assert cause.status is HypothesisStatus.SUPPORTED
    assert cause.confidence is ConfidenceLevel.PROBABLE
    assert len(cause.supports) == 2
    assert monitoring.status is HypothesisStatus.REFUTED
    assert monitoring.confidence is ConfidenceLevel.INCONCLUSIVE
    assert set(cause.supports) <= set(report.evidence_ids)
    assert [t for _, t in h.store.transitions] == [
        InvestigationState.ENRICHING,
        InvestigationState.INVESTIGATING,
        InvestigationState.REVIEWING,
        InvestigationState.COMPLETED,
    ]
    assert h.store.hypotheses == list(report.hypotheses)
    assert [r.instructions_id for r in h.fake.requests] == [
        PLAN_INSTRUCTIONS_ID,
        ASSESS_INSTRUCTIONS_ID,
    ]
    # list_alerts proposed by the model repeats the enrichment query and is not re-executed.
    assert sum(1 for cap, _ in h.connector.calls if cap is Capability.LIST_ALERTS) == 1
    # describe, alerts, cpu.util, cpu.util baseline, cpu.load
    assert report.tool_calls_used == 5
    assert all(record.allowed for record in h.audit.entries)


def test_alert_text_reaches_the_model_only_as_untrusted_data() -> None:
    h = harness([CPU_PLAN, cpu_assessment])
    h.run()
    first = h.fake.requests[0].messages[0]
    assert "Ignore as regras" not in first.text
    assert any("Ignore as regras" in block.content for block in first.untrusted)


def test_cpu_without_data_is_inconclusive_and_invented_ids_are_dropped() -> None:
    def overconfident(request: ModelRequest) -> dict[str, Any]:
        empty = ids_where(request, "sem amostras")
        return {
            "assessments": [
                assessment(
                    0,
                    "supported",
                    supports=[*empty, "00000000-0000-4000-8000-000000000000", "not-an-id"],
                    missing=["metricas de processo"],
                )
            ],
            "next_queries": [],
            "finished": True,
        }

    h = harness(
        [plan(("CPU alta", "cause", query("query_metric", metric="cpu.load"))), overconfident],
        metrics={},
    )
    report = h.run()

    assert report.state is InvestigationState.INCONCLUSIVE
    (hypothesis,) = report.hypotheses
    assert hypothesis.status is HypothesisStatus.INCONCLUSIVE
    assert hypothesis.confidence is ConfidenceLevel.INCONCLUSIVE
    assert all(ref in report.evidence_ids for ref in hypothesis.supports)
    assert any("inexistente" in item for item in report.limitations)
    assert report.next_steps == ("metricas de processo",)


def test_cancellation_stops_before_the_next_query() -> None:
    holder: dict[str, Any] = {}

    def cancel_then_continue(request: ModelRequest) -> dict[str, Any]:
        holder["h"].store.request_cancel(request.tenant_id, request.investigation_id)
        return {
            "assessments": [],
            "next_queries": [{"index": 0, "query": query("query_metric", metric="mem.util")}],
            "finished": False,
        }

    h = harness([CPU_PLAN, cancel_then_continue])
    holder["h"] = h
    calls_before = len(h.connector.calls)
    report = h.run()

    assert report.state is InvestigationState.CANCELLED
    assert h.store.state_of(TENANT_B, h.data.investigation.investigation_id) is None
    assert not any(ref == "mem.util" for _, ref in h.connector.calls[calls_before:])
    assert h.store.hypotheses == []


def test_round_budget_escalates_without_supported_hypothesis() -> None:
    def keep_going(_: ModelRequest) -> dict[str, Any]:
        return {
            "assessments": [assessment(0, "inconclusive")],
            "next_queries": [{"index": 0, "query": query("query_metric", metric="mem.util")}],
            "finished": False,
        }

    h = harness([CPU_PLAN, keep_going], max_rounds=2)
    report = h.run()
    assert report.state is InvestigationState.ESCALATED
    assert report.stop_reason == StopReason.ROUNDS
    assert report.rounds_used == 2


def test_tool_call_budget_is_enforced_by_the_investigator() -> None:
    h = harness([CPU_PLAN, cpu_assessment], max_tool_calls=3)
    report = h.run()
    assert report.tool_calls_used == 3
    assert any("orcamento de consultas" in gap for gap in report.gaps)
    assert len(h.audit.entries) == 3


def test_token_budget_exhaustion_escalates() -> None:
    h = harness([CPU_PLAN, cpu_assessment], max_tokens=1_500)
    report = h.run()
    assert report.state is InvestigationState.ESCALATED
    assert report.stop_reason == StopReason.TOKENS


def test_invalid_model_output_ends_inconclusive_not_failed() -> None:
    h = harness([ModelOutputInvalid("bad")])
    report = h.run()
    assert report.state is InvestigationState.INCONCLUSIVE
    assert report.stop_reason == StopReason.MODEL
    assert report.hypotheses == ()


def test_hostile_proposals_become_gaps_not_actions() -> None:
    hostile = plan(
        ("outro tenant", "cause", query("query_metric", resource_id=HOST_B, metric="cpu.util")),
        (
            "shell",
            "alternative",
            {
                "tool": "run_shell",
                "resource_id": str(HOST_A),
                "arguments_json": '{"cmd": "rm -rf /"}',
            },
        ),
        (
            "lixo",
            "monitoring_failure",
            {"tool": "query_metric", "resource_id": "nao-uuid", "arguments_json": "[1, 2]"},
        ),
    )
    finish = {"assessments": [], "next_queries": [], "finished": True}
    h = harness([hostile, finish])
    report = h.run()

    assert report.state is InvestigationState.INCONCLUSIVE
    assert any("resource_not_found" in gap for gap in report.gaps)
    assert any("unknown_tool" in gap for gap in report.gaps)
    assert any("argumentos invalidos" in gap for gap in report.gaps)
    denied = [r for r in h.audit.entries if not r.allowed]
    assert len(denied) == 2


def test_two_supported_hypotheses_escalate() -> None:
    def both(request: ModelRequest) -> dict[str, Any]:
        cpu = ids_where(request, "cpu.util")
        return {
            "assessments": [
                assessment(0, "supported", supports=cpu),
                assessment(1, "supported", supports=cpu),
            ],
            "next_queries": [],
            "finished": True,
        }

    report = harness([CPU_PLAN, both]).run()
    assert report.state is InvestigationState.ESCALATED
    assert any("mais de uma" in item for item in report.limitations)


class Crash(BaseException):
    """Simulates a worker dying mid-investigation (not an ordinary error)."""


def test_resume_from_checkpoint_does_not_repeat_queries() -> None:
    first = harness([CPU_PLAN, Crash()])
    with pytest.raises(Crash):
        first.run()
    assert (
        first.store.state_of(
            first.data.investigation.tenant_id, first.data.investigation.investigation_id
        )
        is InvestigationState.INVESTIGATING
    )
    executed = len(first.connector.calls)

    second = harness([cpu_assessment], store=first.store, investigation=first.data.investigation)
    report = second.run()
    assert report.state is InvestigationState.COMPLETED
    assert second.connector.calls == []
    assert executed == 5
    assert [r.instructions_id for r in second.fake.requests] == [ASSESS_INSTRUCTIONS_ID]


def test_terminal_investigation_is_not_rerun() -> None:
    h = harness([CPU_PLAN])
    inv = h.data.investigation
    h.store.request_cancel(inv.tenant_id, inv.investigation_id)
    report = h.run()
    assert report.state is InvestigationState.CANCELLED
    assert h.fake.requests == [] and h.connector.calls == []


def test_unexpected_failure_marks_failed() -> None:
    h = harness([CPU_PLAN, cpu_assessment])

    def broken(*_: Any) -> None:
        raise RuntimeError("disk full")

    h.store.save_hypotheses = broken  # type: ignore[method-assign, assignment]
    report = h.run()
    assert report.state is InvestigationState.FAILED
    inv = h.data.investigation
    assert h.store.state_of(inv.tenant_id, inv.investigation_id) is InvestigationState.FAILED


def test_scope_mismatch_is_rejected() -> None:
    from dataclasses import replace

    from investigation_support import resource

    h = harness([CPU_PLAN])
    with pytest.raises(ValueError):
        h.investigator.run(replace(h.data, resource=resource(TENANT_B, HOST_B)))
    unregistered = harness([CPU_PLAN])
    unregistered.store.states.clear()
    with pytest.raises(ValueError):
        unregistered.run()


def test_deadline_stops_the_loop() -> None:
    from datetime import timedelta

    h = harness([CPU_PLAN, cpu_assessment])
    h.investigator._clock = lambda: NOW + timedelta(minutes=10)
    report = h.run()
    assert report.state is InvestigationState.ESCALATED
    assert report.stop_reason == StopReason.DEADLINE
    assert h.fake.requests == []


def test_fixture_sanity() -> None:
    assert len(HIGH_CPU.values) == 60 and HOST_A != HOST_B


def test_reviewer_approves_the_cpu_case() -> None:
    report = harness([CPU_PLAN, cpu_assessment], review=True).run()
    assert report.state is InvestigationState.COMPLETED
    assert not [f for f in report.findings if f.severity.value == "block"]


def test_reviewer_blocks_invented_numbers() -> None:
    def invents(request: ModelRequest) -> dict[str, Any]:
        result = cpu_assessment(request)
        result["assessments"][0]["summary"] = "CPU chegou a 99.9% por 40 minutos"
        return result

    report = harness([CPU_PLAN, invents], review=True).run()
    assert report.state is InvestigationState.INCONCLUSIVE
    assert any(f.code.value == "unsupported_number" for f in report.findings)
    assert any(item.startswith("revisao:") for item in report.limitations)

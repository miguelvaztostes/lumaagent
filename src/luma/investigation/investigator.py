"""Investigator: a bounded, resumable loop of hypotheses and discriminating queries.

The model only proposes hypotheses, queries and assessments. The investigator validates every
reference, runs queries exclusively through the Tool Broker, records evidence through the
Evidence Engine, enforces rounds, tool calls, tokens and deadline, and decides the final state and
confidence deterministically. Checkpoints after each phase let a worker resume without repeating
queries.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from luma.connectors import ResultStatus
from luma.domain import (
    ConfidenceLevel,
    Event,
    Evidence,
    EvidenceQuality,
    Hypothesis,
    HypothesisStatus,
    Investigation,
    InvestigationState,
    Resource,
)
from luma.evidence import EvidenceEngine, NotEvidence
from luma.evidence.redaction import redact
from luma.investigation.schemas import (
    AssessOutput,
    HypothesisAssessment,
    PlanOutput,
    ProposedQuery,
)
from luma.investigation.states import TERMINAL
from luma.investigation.store import InvestigationStore
from luma.models import (
    GuardedModelClient,
    Message,
    ModelBudgetExceeded,
    ModelError,
    ModelRequest,
    Role,
    ToolSchema,
    UntrustedBlock,
)
from luma.review import Finding, Reviewer, Severity
from luma.tools import InvocationContext, ToolBroker, ToolCall
from luma.tools.broker import ResourceResolver
from luma.tools.registry import TOOLS, WindowArguments

PLAN_INSTRUCTIONS_ID = "investigator.plan@v1"
ASSESS_INSTRUCTIONS_ID = "investigator.assess@v1"

PLAN_INSTRUCTIONS = (
    "Voce e o investigador SRE do Luma. Formule de 1 a 3 hipoteses para o alerta, incluindo uma "
    "causa alternativa e a possibilidade de falha de monitoramento quando fizer sentido. Para "
    "cada hipotese proponha UMA consulta discriminante de baixo custo usando somente as "
    "ferramentas listadas e o resource_id informado. arguments_json deve ser um objeto JSON."
)
ASSESS_INSTRUCTIONS = (
    "Avalie cada hipotese apenas com as evidencias fornecidas, citando evidence_id exatos em "
    "supports/refutes. Correlacao temporal ou uma unica metrica nao provam causa. Busque "
    "contraprovas. Se faltar dado, use inconclusive e descreva o que falta em missing. Proponha "
    "no maximo 3 novas consultas discriminantes, ou finished=true se nada mais ajudaria. Nao "
    "invente numeros: use os valores calculados que aparecem nas evidencias."
)


class StopReason(StrEnum):
    FINISHED = "finished"
    NO_QUERIES = "no_queries"
    ROUNDS = "rounds_exhausted"
    TOOL_CALLS = "tool_calls_exhausted"
    TOKENS = "tokens_exhausted"
    DEADLINE = "deadline"
    MODEL = "model_unavailable"


BUDGET_STOPS = frozenset({StopReason.ROUNDS, StopReason.TOOL_CALLS, StopReason.TOKENS})


class CancelledError(Exception):
    """The investigation left the active states (cancelled by a user or another worker)."""


class _Deadline(Exception):
    pass


@dataclass(frozen=True)
class InvestigationInput:
    investigation: Investigation
    resource: Resource
    event: Event | None = None
    primary_metric: str | None = None
    principal: str = "investigator"


@dataclass
class _Hyp:
    claim: str
    kind: str
    status: HypothesisStatus = HypothesisStatus.UNTESTED
    supports: list[str] = field(default_factory=list)
    refutes: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    summary: str = ""


@dataclass
class _Progress:
    phase: InvestigationState = InvestigationState.RECEIVED
    sequence: int = 0
    rounds: int = 0
    tool_calls: int = 0
    evidence_ids: list[str] = field(default_factory=list)
    executed: list[str] = field(default_factory=list)
    hypotheses: list[_Hyp] = field(default_factory=list)
    pending: list[dict[str, Any]] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    stop: str | None = None

    def to_state(self) -> dict[str, Any]:
        return {
            "phase": self.phase.value,
            "rounds": self.rounds,
            "tool_calls": self.tool_calls,
            "evidence_ids": list(self.evidence_ids),
            "executed": list(self.executed),
            "hypotheses": [vars(h).copy() | {"status": h.status.value} for h in self.hypotheses],
            "pending": list(self.pending),
            "gaps": list(self.gaps),
            "limitations": list(self.limitations),
            "stop": self.stop,
        }

    @classmethod
    def from_state(cls, sequence: int, state: dict[str, Any]) -> "_Progress":
        return cls(
            phase=InvestigationState(state["phase"]),
            sequence=sequence,
            rounds=int(state["rounds"]),
            tool_calls=int(state["tool_calls"]),
            evidence_ids=list(state["evidence_ids"]),
            executed=list(state["executed"]),
            hypotheses=[
                _Hyp(**(h | {"status": HypothesisStatus(h["status"])})) for h in state["hypotheses"]
            ],
            pending=list(state["pending"]),
            gaps=list(state["gaps"]),
            limitations=list(state["limitations"]),
            stop=state.get("stop"),
        )


@dataclass(frozen=True)
class InvestigationReport:
    investigation_id: UUID
    state: InvestigationState
    hypotheses: tuple[Hypothesis, ...]
    evidence_ids: tuple[UUID, ...]
    gaps: tuple[str, ...]
    limitations: tuple[str, ...]
    next_steps: tuple[str, ...]
    rounds_used: int
    tool_calls_used: int
    stop_reason: str | None
    findings: tuple[Finding, ...] = ()


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _fingerprint(tool: str, resource_id: str, arguments: dict[str, Any]) -> str:
    canonical = json.dumps([tool, resource_id, arguments], sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


class Investigator:
    def __init__(
        self,
        *,
        model: GuardedModelClient,
        broker: ToolBroker,
        resources: ResourceResolver,
        engine: EvidenceEngine,
        store: InvestigationStore,
        clock: Callable[[], datetime] = _utc_now,
        window: timedelta = timedelta(hours=1),
        baseline_offset: timedelta = timedelta(days=1),
        max_queries_per_round: int = 3,
        reviewer: Reviewer | None = None,
    ) -> None:
        self._reviewer = reviewer
        self._model = model
        self._broker = broker
        self._resources = resources
        self._engine = engine
        self._store = store
        self._clock = clock
        self._window = window
        self._baseline_offset = baseline_offset
        self._max_queries = max_queries_per_round

    # ------------------------------------------------------------------ public

    def run(self, data: InvestigationInput) -> InvestigationReport:
        inv = data.investigation
        if data.resource.tenant_id != inv.tenant_id or data.resource.resource_id != inv.resource_id:
            raise ValueError("resource does not match the investigation scope")
        if data.event is not None and data.event.tenant_id != inv.tenant_id:
            raise ValueError("event does not belong to the investigation tenant")

        saved = self._store.latest_checkpoint(inv.tenant_id, inv.investigation_id)
        progress = _Progress.from_state(*saved) if saved else _Progress()
        current = self._store.state_of(inv.tenant_id, inv.investigation_id)
        if current is None:
            raise ValueError("investigation is not registered")
        if current in TERMINAL:
            return self._report(data, progress, current)

        try:
            if progress.phase is InvestigationState.RECEIVED:
                self._move(data, progress, InvestigationState.ENRICHING)
            if progress.phase is InvestigationState.ENRICHING:
                self._enrich(data, progress)
                self._move(data, progress, InvestigationState.INVESTIGATING)
            if progress.phase is InvestigationState.INVESTIGATING:
                self._investigate(data, progress)
                self._move(data, progress, InvestigationState.REVIEWING)
            final = self._conclude(progress)
            hypotheses = self._hypotheses(data, progress)
            findings: tuple[Finding, ...] = ()
            if self._reviewer is not None:
                review = self._reviewer.review(inv, hypotheses, final, now=self._clock())
                hypotheses, final, findings = list(review.hypotheses), review.state, review.findings
                progress.limitations.extend(
                    f"revisao: {f.detail}" for f in findings if f.severity is Severity.BLOCK
                )
            self._store.save_hypotheses(hypotheses)
            self._move(data, progress, final)
            return self._report(data, progress, final, hypotheses, findings)
        except CancelledError:
            state = self._store.state_of(inv.tenant_id, inv.investigation_id)
            return self._report(data, progress, state or InvestigationState.CANCELLED)
        except Exception:
            progress.limitations.append("falha interna; investigacao interrompida")
            self._store.transition(
                inv.tenant_id, inv.investigation_id, InvestigationState.FAILED, self._clock()
            )
            self._checkpoint(data, progress)
            return self._report(data, progress, InvestigationState.FAILED)

    # ------------------------------------------------------------------ phases

    def _enrich(self, data: InvestigationInput, progress: _Progress) -> None:
        end = self._clock()
        start = end - self._window
        rid = str(data.resource.resource_id)
        self._query(data, progress, "describe_resource", rid, {})
        self._query(
            data, progress, "list_alerts", rid, {"start": start.isoformat(), "end": end.isoformat()}
        )
        if data.primary_metric:
            self._query(
                data,
                progress,
                "query_metric",
                rid,
                {"metric": data.primary_metric, "start": start.isoformat(), "end": end.isoformat()},
                baseline=True,
            )
        self._checkpoint(data, progress)

    def _investigate(self, data: InvestigationInput, progress: _Progress) -> None:
        if not progress.hypotheses:
            plan = self._ask(data, progress, PLAN_INSTRUCTIONS_ID, PLAN_INSTRUCTIONS, PlanOutput)
            if plan is None:
                return
            for proposal in plan.hypotheses:
                progress.hypotheses.append(_Hyp(claim=proposal.claim, kind=proposal.kind))
                progress.pending.append(_pending(len(progress.hypotheses) - 1, proposal.query))
            self._checkpoint(data, progress)

        while True:
            self._run_pending(data, progress)
            self._checkpoint(data, progress)
            assessment = self._ask(
                data, progress, ASSESS_INSTRUCTIONS_ID, ASSESS_INSTRUCTIONS, AssessOutput
            )
            if assessment is None:
                return
            self._apply(data, progress, assessment)
            if assessment.finished:
                progress.stop = StopReason.FINISHED
            elif not progress.pending:
                progress.stop = StopReason.NO_QUERIES
            self._checkpoint(data, progress)
            if progress.stop:
                return

    # ------------------------------------------------------------------ model

    def _ask[T: PlanOutput | AssessOutput](
        self,
        data: InvestigationInput,
        progress: _Progress,
        instructions_id: str,
        instructions: str,
        output_type: type[T],
    ) -> T | None:
        inv = data.investigation
        self._ensure_active(data)
        if progress.rounds >= inv.budget.max_rounds:
            progress.stop = StopReason.ROUNDS
            return None
        if self._clock() >= inv.deadline:
            progress.stop = StopReason.DEADLINE
            return None
        progress.rounds += 1
        request = ModelRequest(
            tenant_id=inv.tenant_id,
            investigation_id=inv.investigation_id,
            instructions_id=instructions_id,
            instructions=instructions,
            messages=(self._context_message(data, progress),),
            tools=tuple(
                ToolSchema(
                    name=spec.name,
                    description=f"capability {spec.capability.value}",
                    parameters=spec.arguments.model_json_schema(),
                )
                for spec in TOOLS.values()
            ),
            max_output_tokens=2_000,
        )
        try:
            result = self._model.complete(request, output_type, token_budget=inv.budget.max_tokens)
        except ModelBudgetExceeded:
            progress.stop = StopReason.TOKENS
            progress.limitations.append("orcamento de tokens esgotado")
            return None
        except ModelError as error:
            progress.stop = StopReason.MODEL
            progress.limitations.append(
                f"modelo indisponivel ou resposta invalida ({type(error).__name__})"
            )
            return None
        return result.output

    def _context_message(self, data: InvestigationInput, progress: _Progress) -> Message:
        res = data.resource
        lines = [
            f"resource_id: {res.resource_id}",
            f"recurso: provider={res.provider} ambiente={res.environment.value} "
            f"criticidade={res.criticality.value}",
            f"agora (UTC): {self._clock().isoformat()}",
            f"janela padrao: ultimos {int(self._window.total_seconds() // 60)} minutos",
            f"rodadas usadas: {progress.rounds}/{data.investigation.budget.max_rounds}; "
            f"consultas usadas: {progress.tool_calls}/{data.investigation.budget.max_tool_calls}",
        ]
        if progress.hypotheses:
            lines.append("Hipoteses (indice: status):")
            lines.extend(
                f"  {index}: {hyp.status.value}" for index, hyp in enumerate(progress.hypotheses)
            )
        if progress.gaps:
            lines.append("Lacunas: " + "; ".join(progress.gaps[-10:]))
        blocks: list[UntrustedBlock] = []
        if data.event is not None:
            ev = data.event
            blocks.append(
                UntrustedBlock(
                    source=f"alert:{ev.source}",
                    content=json.dumps(
                        {
                            "title": ev.title,
                            "severity": ev.severity.value,
                            "state": ev.state.value,
                            "occurred_at": ev.occurred_at.isoformat(),
                            "labels": ev.labels,
                        },
                        sort_keys=True,
                    ),
                )
            )
        for index, hyp in enumerate(progress.hypotheses):
            blocks.append(UntrustedBlock(source=f"hypothesis:{index}", content=hyp.claim))
        for evidence in self._evidence(data, progress):
            blocks.append(
                UntrustedBlock(
                    source=f"evidence:{evidence.evidence_id}", content=_describe(evidence)
                )
            )
        return Message(role=Role.USER, text="\n".join(lines), untrusted=tuple(blocks[-60:]))

    # ------------------------------------------------------------------ tools

    def _run_pending(self, data: InvestigationInput, progress: _Progress) -> None:
        pending, progress.pending = progress.pending, []
        for item in pending[: self._max_queries]:
            arguments = _parse_arguments(item["arguments_json"])
            if arguments is None:
                progress.gaps.append(f"{item['tool'][:64]}: argumentos invalidos descartados")
                continue
            self._query(data, progress, item["tool"], item["resource_id"], arguments)

    def _query(
        self,
        data: InvestigationInput,
        progress: _Progress,
        tool: str,
        resource_id: str,
        arguments: dict[str, Any],
        *,
        baseline: bool = False,
    ) -> None:
        inv = data.investigation
        self._ensure_active(data)
        if self._clock() >= inv.deadline:
            progress.stop = StopReason.DEADLINE
            return
        spec = TOOLS.get(tool)
        if spec is not None and issubclass(spec.arguments, WindowArguments):
            end = self._clock()
            arguments = {
                "start": (end - self._window).isoformat(),
                "end": end.isoformat(),
            } | arguments
        fingerprint = _fingerprint(tool, resource_id, arguments)
        if fingerprint in progress.executed:
            return
        try:
            rid = UUID(resource_id)
        except ValueError:
            progress.gaps.append(f"{tool[:64]}: resource_id invalido")
            return
        if progress.tool_calls >= inv.budget.max_tool_calls:
            progress.stop = StopReason.TOOL_CALLS
            progress.gaps.append(f"{tool[:64]}: orcamento de consultas esgotado")
            return

        progress.tool_calls += 1
        progress.executed.append(fingerprint)
        context = self._context(data)
        outcome = self._broker.invoke(
            context, ToolCall(tool=tool, resource_id=rid, arguments=arguments)
        )
        if not outcome.decision.allowed or outcome.result is None:
            progress.gaps.append(
                f"{tool[:64]}: negado ({outcome.decision.reason or 'sem resultado'})"
            )
            return
        resource = self._resources.resolve(inv.tenant_id, rid)
        if resource is None or resource.tenant_id != inv.tenant_id or spec is None:
            progress.gaps.append(f"{tool}: recurso fora do escopo")
            return

        baseline_result = None
        if baseline and outcome.result.status is ResultStatus.OK:
            baseline_result = self._baseline(data, progress, tool, rid, arguments)

        window = None
        if issubclass(spec.arguments, WindowArguments):
            window = (
                datetime.fromisoformat(str(arguments["start"])),
                datetime.fromisoformat(str(arguments["end"])),
            )
        try:
            evidence = self._engine.build(
                tenant_id=inv.tenant_id,
                investigation_id=inv.investigation_id,
                resource=resource,
                tool=spec.name,
                tool_version=spec.version,
                arguments=arguments,
                result=outcome.result,
                window=window,
                baseline=baseline_result,
                label=str(arguments.get("metric", tool)),
            )
        except NotEvidence:
            progress.gaps.append(f"{tool}: {outcome.result.status.value} em {resource.provider}")
            return
        except ValueError:
            progress.gaps.append(f"{tool}: resultado descartado na validacao")
            return
        self._store.record_evidence(evidence)
        progress.evidence_ids.append(str(evidence.evidence_id))

    def _baseline(
        self,
        data: InvestigationInput,
        progress: _Progress,
        tool: str,
        rid: UUID,
        arguments: dict[str, Any],
    ) -> Any:
        if progress.tool_calls >= data.investigation.budget.max_tool_calls:
            return None
        shifted = dict(arguments)
        for key in ("start", "end"):
            shifted[key] = (
                datetime.fromisoformat(str(arguments[key])) - self._baseline_offset
            ).isoformat()
        progress.tool_calls += 1
        outcome = self._broker.invoke(
            self._context(data), ToolCall(tool=tool, resource_id=rid, arguments=shifted)
        )
        if not outcome.decision.allowed:
            progress.gaps.append(f"baseline de {tool}: negado ({outcome.decision.reason})")
            return None
        return outcome.result

    def _context(self, data: InvestigationInput) -> InvocationContext:
        inv = data.investigation
        return InvocationContext(
            tenant_id=inv.tenant_id,
            investigation_id=inv.investigation_id,
            principal=data.principal,
            deadline=inv.deadline,
            budget=inv.budget,
        )

    # ------------------------------------------------------------------ assessment

    def _apply(self, data: InvestigationInput, progress: _Progress, output: AssessOutput) -> None:
        known = {e.evidence_id: e for e in self._evidence(data, progress)}
        for assessment in output.assessments:
            if assessment.index >= len(progress.hypotheses):
                progress.limitations.append("avaliacao para hipotese inexistente descartada")
                continue
            self._assess(progress, progress.hypotheses[assessment.index], assessment, known)
        for proposal in output.next_queries[: self._max_queries]:
            if proposal.index < len(progress.hypotheses):
                progress.pending.append(_pending(proposal.index, proposal.query))

    def _assess(
        self,
        progress: _Progress,
        hyp: _Hyp,
        assessment: HypothesisAssessment,
        known: dict[UUID, Evidence],
    ) -> None:
        supports = _valid_refs(assessment.supports, known)
        refutes = _valid_refs(assessment.refutes, known)
        dropped = len(assessment.supports) + len(assessment.refutes) - len(supports) - len(refutes)
        if dropped:
            progress.limitations.append(
                f"{dropped} referencia(s) de evidencia inexistente(s) descartada(s)"
            )
        overlap = set(supports) & set(refutes)
        supports = [ref for ref in supports if ref not in overlap]
        refutes = [ref for ref in refutes if ref not in overlap]

        status = HypothesisStatus(assessment.status)
        usable_support = [
            ref for ref in supports if known[UUID(ref)].quality is not EvidenceQuality.UNKNOWN
        ]
        if status is HypothesisStatus.SUPPORTED and (not usable_support or overlap):
            status = HypothesisStatus.INCONCLUSIVE
        if status is HypothesisStatus.REFUTED and not refutes:
            status = HypothesisStatus.INCONCLUSIVE
        hyp.status = status
        hyp.supports = supports
        hyp.refutes = refutes
        hyp.missing = [redact(item).text[:200] for item in assessment.missing]
        hyp.summary = redact(assessment.summary).text[:600]

    # ------------------------------------------------------------------ conclusion

    def _conclude(self, progress: _Progress) -> InvestigationState:
        supported = [h for h in progress.hypotheses if h.status is HypothesisStatus.SUPPORTED]
        if len(supported) > 1:
            progress.limitations.append("mais de uma hipotese sustentada: escalado para humano")
            return InvestigationState.ESCALATED
        if supported:
            if progress.stop in BUDGET_STOPS or progress.stop == StopReason.DEADLINE:
                progress.limitations.append("orcamento ou prazo atingido antes de esgotar testes")
            return InvestigationState.COMPLETED
        if progress.stop in BUDGET_STOPS or progress.stop == StopReason.DEADLINE:
            progress.limitations.append("orcamento ou prazo esgotado sem conclusao sustentada")
            return InvestigationState.ESCALATED
        return InvestigationState.INCONCLUSIVE

    def _hypotheses(self, data: InvestigationInput, progress: _Progress) -> list[Hypothesis]:
        inv = data.investigation
        known = {e.evidence_id: e for e in self._evidence(data, progress)}
        result = []
        for hyp in progress.hypotheses:
            result.append(
                Hypothesis(
                    tenant_id=inv.tenant_id,
                    hypothesis_id=uuid4(),
                    investigation_id=inv.investigation_id,
                    claim=redact(hyp.claim).text[:500] or "hipotese sem texto",
                    status=hyp.status,
                    confidence=_confidence(hyp, known),
                    supports=tuple(UUID(ref) for ref in hyp.supports),
                    refutes=tuple(UUID(ref) for ref in hyp.refutes),
                    missing=tuple(item[:200] for item in hyp.missing if item),
                    reasoning_summary=hyp.summary or "sem resumo",
                )
            )
        return result

    # ------------------------------------------------------------------ helpers

    def _evidence(self, data: InvestigationInput, progress: _Progress) -> list[Evidence]:
        inv = data.investigation
        return self._store.evidence(
            inv.tenant_id, inv.investigation_id, [UUID(ref) for ref in progress.evidence_ids]
        )

    def _ensure_active(self, data: InvestigationInput) -> None:
        inv = data.investigation
        state = self._store.state_of(inv.tenant_id, inv.investigation_id)
        if state is None or state in TERMINAL:
            raise CancelledError

    def _move(
        self, data: InvestigationInput, progress: _Progress, target: InvestigationState
    ) -> None:
        inv = data.investigation
        moved = self._store.transition(
            inv.tenant_id,
            inv.investigation_id,
            target,
            self._clock(),
            model_version=self._model.model,
        )
        if not moved:
            raise CancelledError
        progress.phase = target
        self._checkpoint(data, progress)

    def _checkpoint(self, data: InvestigationInput, progress: _Progress) -> None:
        inv = data.investigation
        progress.sequence += 1
        self._store.save_checkpoint(
            inv.tenant_id, inv.investigation_id, progress.sequence, progress.to_state()
        )

    def _report(
        self,
        data: InvestigationInput,
        progress: _Progress,
        state: InvestigationState,
        hypotheses: list[Hypothesis] | None = None,
        findings: tuple[Finding, ...] = (),
    ) -> InvestigationReport:
        next_steps = sorted({item for hyp in progress.hypotheses for item in hyp.missing})
        return InvestigationReport(
            investigation_id=data.investigation.investigation_id,
            state=state,
            hypotheses=tuple(hypotheses or ()),
            evidence_ids=tuple(UUID(ref) for ref in progress.evidence_ids),
            gaps=tuple(progress.gaps),
            limitations=tuple(dict.fromkeys(progress.limitations)),
            next_steps=tuple(next_steps),
            rounds_used=progress.rounds,
            tool_calls_used=progress.tool_calls,
            stop_reason=progress.stop,
            findings=findings,
        )


def _pending(index: int, query: ProposedQuery) -> dict[str, Any]:
    return {
        "index": index,
        "tool": query.tool,
        "resource_id": query.resource_id,
        "arguments_json": query.arguments_json,
    }


def _parse_arguments(raw: str) -> dict[str, Any] | None:
    try:
        value = json.loads(raw) if raw.strip() else {}
    except ValueError:
        return None
    return value if isinstance(value, dict) and len(value) <= 16 else None


def _valid_refs(refs: list[str], known: dict[UUID, Evidence]) -> list[str]:
    valid: list[str] = []
    for ref in refs:
        try:
            parsed = UUID(ref)
        except ValueError:
            continue
        if parsed in known and str(parsed) not in valid:
            valid.append(str(parsed))
    return valid


def _confidence(hyp: _Hyp, known: dict[UUID, Evidence]) -> ConfidenceLevel:
    """Backend-assigned. The model never sets confidence; CONFIRMED needs a human reviewer."""
    if hyp.status is not HypothesisStatus.SUPPORTED:
        return ConfidenceLevel.INCONCLUSIVE
    valid = [
        ref
        for ref in hyp.supports
        if UUID(ref) in known and known[UUID(ref)].quality is EvidenceQuality.VALID
    ]
    if len(valid) >= 2 and not hyp.refutes:
        return ConfidenceLevel.PROBABLE
    return ConfidenceLevel.POSSIBLE


def _describe(evidence: Evidence) -> str:
    payload: dict[str, Any] = {
        "evidence_id": str(evidence.evidence_id),
        "source": evidence.source,
        "quality": evidence.quality.value,
        "unit": evidence.unit,
        "interval": [evidence.interval_start.isoformat(), evidence.interval_end.isoformat()],
        "summary": evidence.summary,
    }
    if evidence.statistics is not None:
        payload["statistics"] = evidence.statistics.model_dump(mode="json", exclude_none=True)
    return json.dumps(payload, sort_keys=True)


__all__ = [
    "ASSESS_INSTRUCTIONS_ID",
    "PLAN_INSTRUCTIONS_ID",
    "CancelledError",
    "InvestigationInput",
    "InvestigationReport",
    "Investigator",
    "StopReason",
]

"""Blameless postmortem and status-update drafts built only from a finished investigation.

Every sentence is either copied from recorded data (events, state changes, evidence,
hypotheses, human feedback) or marked as a gap for the team to fill. Nothing here sends
anything: status updates are drafts that a person copies to their own channel.

Text that came from alerts, tools or people is untrusted. It is flattened to one line,
shortened and escaped so it cannot inject markdown structure, links or HTML.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from luma.domain.enums import InvestigationState
from luma.workspace.service import (
    EvidenceView,
    Feedback,
    InvestigationDetail,
    Outcome,
    TimelineEntry,
    TimelineKind,
    Verdict,
)

SYSTEM_ACTORS = frozenset({"luma", "worker", "system", "zabbix", "alertmanager", "prometheus"})
RESPONDER = "responder"
MAX_TIMELINE = 60
_ESCAPE = re.compile(r"([\\`*_\[\]<>#|!~])")
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class IncidentRecord:
    detail: InvestigationDetail
    timeline: tuple[TimelineEntry, ...]
    evidence: tuple[EvidenceView, ...]


@dataclass(frozen=True, slots=True)
class Draft:
    kind: str
    name: str
    content: str
    gaps: tuple[str, ...]


def inline(text: str | None, limit: int = 300) -> str:
    """One escaped line of untrusted text."""
    if not text:
        return ""
    flat = _SPACES.sub(" ", text).strip()
    if len(flat) > limit:
        flat = flat[: limit - 1].rstrip() + "…"
    return _ESCAPE.sub(r"\\\1", flat)


def actor(name: str | None) -> str:
    """Blameless: systems keep their name, every person becomes a role."""
    if not name:
        return "-"
    lowered = name.lower()
    if lowered in SYSTEM_ACTORS or lowered.startswith(("luma:", "system:")):
        return inline(name, 40)
    return RESPONDER


def _utc(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def _minutes(start: datetime, end: datetime) -> str:
    total = int((end - start).total_seconds() // 60)
    return f"{total} min" if total < 120 else f"{total // 60} h {total % 60} min"


def _first(entries: tuple[TimelineEntry, ...], kind: TimelineKind) -> TimelineEntry | None:
    return next((entry for entry in entries if entry.kind is kind), None)


def _terminal(entries: tuple[TimelineEntry, ...]) -> TimelineEntry | None:
    terminal = {
        InvestigationState.COMPLETED.value,
        InvestigationState.INCONCLUSIVE.value,
        InvestigationState.ESCALATED.value,
        InvestigationState.CANCELLED.value,
        InvestigationState.FAILED.value,
    }
    found = [e for e in entries if e.kind is TimelineKind.STATE and e.title in terminal]
    return found[-1] if found else None


def _human_cause(feedback: tuple[Feedback, ...]) -> Feedback | None:
    accepted = (Verdict.CONFIRMED, Verdict.PARTIALLY_CORRECT)
    for item in reversed(feedback):
        if item.verdict in accepted and item.actual_cause:
            return item
    return None


def _outcome(feedback: tuple[Feedback, ...]) -> Outcome:
    for item in reversed(feedback):
        if item.outcome is not Outcome.UNKNOWN:
            return item.outcome
    return Outcome.UNKNOWN


def postmortem(record: IncidentRecord) -> Draft:
    detail = record.detail
    summary = detail.summary
    gaps: list[str] = [
        "Impacto em usuarios e negocio: preencher com o time",
        "Revisar o texto para manter a linguagem sem culpa antes de publicar",
    ]
    first_event = _first(record.timeline, TimelineKind.EVENT)
    end = _terminal(record.timeline)
    cause = _human_cause(detail.feedback)
    outcome = _outcome(detail.feedback)
    supported = [h for h in detail.hypotheses if h.status == "supported"]
    evidence_ids = {item.evidence_id for item in record.evidence}

    lines = [
        f"# Postmortem (rascunho): {inline(summary.resource_name) or 'recurso sem nome'}",
        "",
        "> Rascunho gerado pela Luma a partir da investigacao. Revisao humana obrigatoria.",
        "> Formato sem culpa: pessoas aparecem como papel, nunca por nome.",
        "",
        "## Resumo",
        "",
        f"- Investigacao: `{detail.summary.investigation_id}`",
        f"- Incidente: {inline(summary.incident_id) or 'nao registrado'}",
        f"- Estado final da investigacao: **{summary.state.value}**",
        f"- Resultado informado pelo time: **{outcome.value}**",
    ]
    if first_event and end:
        lines.append(
            f"- Do primeiro alerta ao fim da investigacao: {_minutes(first_event.at, end.at)} "
            "(nao e a duracao do incidente)"
        )
    lines += ["", "## Impacto", "", "_A preencher: usuarios afetados, duracao, perda estimada._"]

    lines += ["", "## Causa", ""]
    if cause:
        lines.append(
            f"Causa informada pelo time ({cause.verdict.value}): {inline(cause.actual_cause)}"
        )
    elif supported:
        lines.append(
            "**INCONCLUSIVO**: nenhuma causa confirmada por pessoas. Hipoteses sustentadas:"
        )
        lines += [f"- {inline(h.claim)} (confianca: {h.confidence})" for h in supported]
        gaps.append("Causa raiz nao confirmada pelo time")
    else:
        lines.append(
            "**INCONCLUSIVO**: a investigacao nao sustentou uma causa e o time nao informou."
        )
        gaps.append("Causa raiz desconhecida")

    lines += ["", "## Hipoteses avaliadas", ""]
    if detail.hypotheses:
        lines += [
            "| Hipotese | Status | Confianca | Evidencias a favor | Contra |",
            "|---|---|---|---|---|",
        ]
        for h in detail.hypotheses:
            supports = [str(e)[:8] for e in h.supports if e in evidence_ids]
            refutes = [str(e)[:8] for e in h.refutes if e in evidence_ids]
            lines.append(
                f"| {inline(h.claim, 160)} | {h.status} | {h.confidence} | "
                f"{', '.join(supports) or '-'} | {', '.join(refutes) or '-'} |"
            )
    else:
        lines.append("_Nenhuma hipotese registrada._")

    lines += ["", "## Linha do tempo (UTC)", ""]
    shown = record.timeline[:MAX_TIMELINE]
    for entry in shown:
        lines.append(
            f"- {_utc(entry.at)} [{entry.kind.value}] "
            f"{inline(entry.title, 200)} ({actor(entry.actor)})"
        )
    if len(record.timeline) > MAX_TIMELINE:
        lines.append(f"- ... {len(record.timeline) - MAX_TIMELINE} entradas omitidas")
    if not shown:
        gaps.append("Linha do tempo vazia")

    lines += ["", "## Evidencias", ""]
    for item in record.evidence[:30]:
        lines.append(
            f"- `{str(item.evidence_id)[:8]}` {inline(item.source, 40)} ({item.quality}), "
            f"{_utc(item.interval_start)} a {_utc(item.interval_end)}: {inline(item.summary, 200)}"
        )
    if not record.evidence:
        lines.append("_Nenhuma evidencia coletada._")
        gaps.append("Sem evidencias: conclusoes dependem so do relato do time")

    lines += ["", "## Lacunas e limitacoes da investigacao", ""]
    notes = [*detail.gaps, *detail.limitations]
    lines += [f"- {inline(note, 200)}" for note in notes] or ["- nenhuma registrada"]

    lines += ["", "## Acoes tomadas", ""]
    actions = [item for item in detail.feedback if item.action_taken]
    lines += [f"- {inline(item.action_taken)} ({RESPONDER})" for item in actions] or [
        "_A preencher._"
    ]

    lines += [
        "",
        "## O que funcionou, o que nao funcionou, onde tivemos sorte",
        "",
        "_A preencher em reuniao sem culpa._",
        "",
        "## Itens de acao",
        "",
        "| Acao | Tipo (prevenir, detectar, mitigar) | Dono | Prazo |",
        "|---|---|---|---|",
        "| _a preencher_ | | | |",
        "",
    ]
    if not detail.feedback:
        gaps.append("Sem feedback do time sobre a investigacao")
    return Draft("postmortem", "postmortem.md", "\n".join(lines), tuple(gaps))


def status_updates(record: IncidentRecord) -> Draft:
    detail = record.detail
    name = inline(detail.summary.resource_name) or "o servico afetado"
    outcome = _outcome(detail.feedback)
    lines = [
        "# Comunicados de status (rascunhos)",
        "",
        "> A Luma nunca envia comunicados. Copie, revise e publique no canal do time.",
        "> Preencha os campos entre colchetes antes de publicar.",
        "",
        "## 1. Investigando",
        "",
        f"Estamos investigando uma degradacao em {name}. Proxima atualizacao em [30 minutos].",
    ]
    if outcome in (Outcome.MITIGATED, Outcome.RESOLVED):
        lines += [
            "",
            "## 2. Mitigado",
            "",
            f"Aplicamos uma mitigacao em {name} e estamos acompanhando. "
            "Impacto observado: [descrever]. Proxima atualizacao em [1 hora].",
        ]
    if outcome is Outcome.RESOLVED:
        lines += [
            "",
            "## 3. Resolvido",
            "",
            f"O problema em {name} foi resolvido as [hora]. "
            "Publicaremos um resumo do que aconteceu e das acoes de prevencao.",
        ]
    lines.append("")
    gaps = ("Confirmar horarios e impacto antes de publicar",)
    return Draft("status_update", "status-updates.md", "\n".join(lines), gaps)


def generate(record: IncidentRecord) -> list[Draft]:
    return [postmortem(record), status_updates(record)]

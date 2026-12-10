"""Toil inventory: recurring alerts and the manual work people logged for them.

Follows the SRE book's definition: toil is manual, repetitive, automatable, tactical, has no
enduring value and grows with the service. Luma can only measure what was recorded
(alerts and feedback); time spent per occurrence is always a gap for the team to fill.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from luma.postmortem.generator import inline

_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_SPACES = re.compile(r"\s+")
TOP = 25


def signature(title: str) -> str:
    """Group alerts that differ only by numbers or addresses."""
    text = _IP.sub("<ip>", title.lower())
    text = _NUMBER.sub("#", text)
    return _SPACES.sub(" ", text).strip()[:160]


@dataclass
class AlertGroup:
    signature: str
    sample: str
    count: int = 0
    resources: set[str] = field(default_factory=set)
    investigations: set[str] = field(default_factory=set)
    actions: list[str] = field(default_factory=list)
    first: datetime | None = None
    last: datetime | None = None

    def add(self, resource: str, at: datetime, investigation: str | None) -> None:
        self.count += 1
        self.resources.add(resource)
        if investigation:
            self.investigations.add(investigation)
        self.first = at if self.first is None or at < self.first else self.first
        self.last = at if self.last is None or at > self.last else self.last

    @property
    def repeated_action(self) -> tuple[str, int] | None:
        if not self.actions:
            return None
        action, times = Counter(a.strip().lower() for a in self.actions).most_common(1)[0]
        return (action, times) if times >= 2 else None

    @property
    def score(self) -> int:
        return self.count * (3 if self.repeated_action else 2 if self.actions else 1)


def next_step(group: AlertGroup) -> str:
    if group.repeated_action:
        return "Candidato a runbook e depois a automacao: a mesma acao manual se repete"
    if group.actions:
        return "Escrever runbook com as acoes registradas e medir o tempo gasto"
    if group.count >= 5:
        return "Alerta frequente sem acao registrada: avaliar se e acionavel ou ruido"
    return "Acompanhar"


def inventory(groups: list[AlertGroup], days: int, now: datetime) -> tuple[str, tuple[str, ...]]:
    ranked = sorted(groups, key=lambda g: (-g.score, -g.count, g.signature))[:TOP]
    lines = [
        f"# Inventario de toil (ultimos {days} dias)",
        "",
        f"> Gerado em {now:%Y-%m-%d %H:%M} UTC a partir de alertas e do feedback do time.",
        "> Toil: trabalho manual, repetitivo, automatizavel, tatico, sem valor duradouro",
        "> e que cresce junto com o servico. Meta do livro de SRE: no maximo 50% do tempo.",
        "",
    ]
    if not ranked:
        lines += ["Nenhum alerta no periodo.", ""]
        return "\n".join(lines), ("Sem alertas no periodo: nada a medir ainda",)
    lines += [
        "| # | Alerta (agrupado) | Ocorrencias | Recursos | Acao manual que se repete "
        "| Proximo passo |",
        "|---|---|---|---|---|---|",
    ]
    for index, group in enumerate(ranked, start=1):
        repeated = group.repeated_action
        action = f"{inline(repeated[0], 80)} ({repeated[1]}x)" if repeated else "-"
        lines.append(
            f"| {index} | {inline(group.sample, 100)} | {group.count} | {len(group.resources)} | "
            f"{action} | {next_step(group)} |"
        )
    lines += [
        "",
        "## Como usar",
        "",
        "1. Para cada item, o time anota quantos minutos gasta por ocorrencia.",
        "2. Escolha os itens com mais horas por mes e gere o runbook pela Luma.",
        "3. Rode o runbook manualmente algumas vezes. Depois gere o playbook Ansible e teste em",
        "   `--check --diff` antes de qualquer execucao real.",
        "4. Itens sem acao e com muitas ocorrencias costumam ser ruido: ajuste ou remova o alerta.",
        "",
    ]
    gaps = ("Tempo gasto por ocorrencia nao e registrado: preencher com o time",)
    return "\n".join(lines), gaps

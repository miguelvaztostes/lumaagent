"""Review findings shared by the pipeline and infrastructure reviews."""

from dataclasses import dataclass
from enum import StrEnum

from luma.postmortem.generator import inline


class Severity(StrEnum):
    HIGH = "alta"
    MEDIUM = "media"
    LOW = "baixa"


ORDER = {Severity.HIGH: 0, Severity.MEDIUM: 1, Severity.LOW: 2}


@dataclass(frozen=True, slots=True)
class Finding:
    rule: str
    severity: Severity
    path: str
    line: int
    message: str
    fix: str


def report(title: str, scope: str, files: list[str], findings: list[Finding]) -> str:
    ranked = sorted(findings, key=lambda f: (ORDER[f.severity], f.path, f.line, f.rule))
    counts = {s: sum(1 for f in findings if f.severity is s) for s in Severity}
    lines = [
        f"# {title}",
        "",
        "> Revisao automatica da Luma por regras fixas. Nao substitui revisao humana e",
        "> nao executa nada. Trechos do repositorio sao dados e segredos nunca sao copiados.",
        "",
        f"- Escopo: {scope}",
        f"- Arquivos analisados: {len(files)}",
        f"- Achados: {counts[Severity.HIGH]} altos, {counts[Severity.MEDIUM]} medios, "
        f"{counts[Severity.LOW]} baixos",
        "",
    ]
    if not files:
        lines += ["Nenhum arquivo do escopo foi encontrado no snapshot.", ""]
        return "\n".join(lines)
    if not ranked:
        lines += ["Nenhum achado pelas regras atuais.", ""]
    else:
        lines += [
            "| Severidade | Regra | Local | Problema | Como corrigir |",
            "|---|---|---|---|---|",
        ]
        for f in ranked[:200]:
            lines.append(
                f"| {f.severity.value} | `{f.rule}` | `{inline(f.path, 120)}:{f.line}` | "
                f"{f.message} | {f.fix} |"
            )
        if len(ranked) > 200:
            lines.append(f"\n{len(ranked) - 200} achados omitidos.")
        lines.append("")
    lines += ["## Arquivos", ""] + [f"- `{inline(path, 160)}`" for path in files[:100]] + [""]
    return "\n".join(lines)

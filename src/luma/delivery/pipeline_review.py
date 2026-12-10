"""Rule-based review of CI/CD definitions (GitHub Actions and GitLab CI)."""

import re
from typing import Any

import yaml

from luma.delivery.findings import Finding, Severity
from luma.discovery.snapshot import SnapshotFile
from luma.modes.secrets import find_secrets

TEST_COMMAND = re.compile(
    r"\b(pytest|tox|npm (run )?test|yarn test|pnpm test|go test|mvn\b.*\b(test|verify)|"
    r"gradle\w* (test|check)|cargo test|dotnet test|rspec|phpunit|make test)\b"
)
DEPLOY_WORD = re.compile(r"deploy|release|publish|prod", re.IGNORECASE)
PINNED = re.compile(r"@[0-9a-f]{40}$")
PIPE_TO_SHELL = re.compile(r"(curl|wget)[^|\n]*\|\s*(sudo\s+)?(ba|z)?sh\b")
ECHO_SECRET = re.compile(r"(echo|printf|cat)\b[^\n]*\$\{\{\s*secrets\.")


def is_pipeline(path: str) -> bool:
    return (
        path.startswith(".github/workflows/") and path.endswith((".yml", ".yaml"))
    ) or path.endswith(".gitlab-ci.yml")


def _line(content: str, needle: str, default: int = 1) -> int:
    for number, text in enumerate(content.splitlines(), start=1):
        if needle in text:
            return number
    return default


def _line_rules(item: SnapshotFile) -> list[Finding]:
    found: list[Finding] = []
    for secret in find_secrets(item.content):
        found.append(
            Finding(
                "secret-literal",
                Severity.HIGH,
                item.path,
                secret.line,
                f"Valor com cara de segredo ({secret.rule})",
                "Mover para o cofre de segredos do CI e trocar a credencial",
            )
        )
    for number, text in enumerate(item.content.splitlines(), start=1):
        stripped = text.strip()
        if stripped.startswith(("uses:", "- uses:")):
            ref = stripped.split("uses:", 1)[1].strip().strip("'\"")
            if not ref.startswith(("./", "docker://")) and not PINNED.search(ref):
                found.append(
                    Finding(
                        "action-not-pinned",
                        Severity.MEDIUM,
                        item.path,
                        number,
                        "Action referenciada por tag ou branch, nao por SHA",
                        "Fixar pelo SHA completo do commit e manter a tag em comentario",
                    )
                )
        if PIPE_TO_SHELL.search(stripped):
            found.append(
                Finding(
                    "pipe-to-shell",
                    Severity.HIGH,
                    item.path,
                    number,
                    "Script baixado e executado direto no shell",
                    "Baixar, conferir checksum ou assinatura e so entao executar",
                )
            )
        if ECHO_SECRET.search(stripped):
            found.append(
                Finding(
                    "secret-echo",
                    Severity.HIGH,
                    item.path,
                    number,
                    "Segredo impresso ou copiado no log",
                    "Passar o segredo por variavel de ambiente sem imprimir",
                )
            )
        if re.search(r"continue-on-error:\s*true|allow_failure:\s*true", stripped):
            found.append(
                Finding(
                    "failure-ignored",
                    Severity.LOW,
                    item.path,
                    number,
                    "Falha de etapa e ignorada",
                    "Remover ou limitar a etapas que nao protegem a entrega",
                )
            )
    return found


def _github(item: SnapshotFile, doc: dict[Any, Any]) -> list[Finding]:
    found: list[Finding] = []
    content = item.content
    triggers = doc.get("on", doc.get(True, {}))  # PyYAML reads bare `on` as True
    names = set(triggers) if isinstance(triggers, (dict, list)) else {triggers}
    permissions = doc.get("permissions")
    if permissions is None:
        found.append(
            Finding(
                "permissions-missing",
                Severity.MEDIUM,
                item.path,
                1,
                "Sem `permissions` no topo: o token pode ter escrita por padrao",
                "Declarar `permissions: contents: read` e ampliar so no job que precisa",
            )
        )
    elif permissions == "write-all":
        found.append(
            Finding(
                "permissions-write-all",
                Severity.HIGH,
                item.path,
                _line(content, "write-all"),
                "Token com escrita em tudo",
                "Listar so as permissoes necessarias por job",
            )
        )
    if "pull_request_target" in names and "github.event.pull_request.head" in content:
        found.append(
            Finding(
                "pr-target-checkout",
                Severity.HIGH,
                item.path,
                _line(content, "pull_request.head"),
                "`pull_request_target` com checkout do PR roda codigo externo com segredos",
                "Usar `pull_request` ou separar o job que le segredos do codigo do PR",
            )
        )
    jobs = doc.get("jobs") or {}
    runs_tests = bool(TEST_COMMAND.search(content))
    for name, job in jobs.items() if isinstance(jobs, dict) else []:
        if not isinstance(job, dict):
            continue
        line = _line(content, f"{name}:")
        runner = str(job.get("runs-on", ""))
        if "self-hosted" in runner and ("pull_request" in names or "pull_request_target" in names):
            found.append(
                Finding(
                    "self-hosted-on-pr",
                    Severity.MEDIUM,
                    item.path,
                    line,
                    f"Job `{name}` roda em runner proprio disparado por PR",
                    "Usar runner efemero ou restringir a branches protegidas",
                )
            )
        if DEPLOY_WORD.search(str(name)):
            if not job.get("environment"):
                found.append(
                    Finding(
                        "deploy-without-environment",
                        Severity.MEDIUM,
                        item.path,
                        line,
                        f"Job de entrega `{name}` sem `environment` (sem aprovacao nem regras)",
                        "Usar `environment` com revisores obrigatorios para producao",
                    )
                )
            if not job.get("needs"):
                found.append(
                    Finding(
                        "deploy-without-needs",
                        Severity.MEDIUM,
                        item.path,
                        line,
                        f"Job de entrega `{name}` nao depende de testes",
                        "Declarar `needs` com os jobs de teste e build",
                    )
                )
            if not doc.get("concurrency") and not job.get("concurrency"):
                found.append(
                    Finding(
                        "deploy-without-concurrency",
                        Severity.LOW,
                        item.path,
                        line,
                        f"Duas entregas de `{name}` podem rodar ao mesmo tempo",
                        "Declarar `concurrency` por ambiente",
                    )
                )
    if jobs and not runs_tests:
        found.append(
            Finding(
                "no-tests",
                Severity.MEDIUM,
                item.path,
                1,
                "Nenhum comando de teste reconhecido no pipeline",
                "Rodar os testes antes de build e entrega",
            )
        )
    return found


def _gitlab(item: SnapshotFile, doc: dict[Any, Any]) -> list[Finding]:
    found: list[Finding] = []
    content = item.content
    if not TEST_COMMAND.search(content):
        found.append(
            Finding(
                "no-tests",
                Severity.MEDIUM,
                item.path,
                1,
                "Nenhum comando de teste reconhecido no pipeline",
                "Rodar os testes antes de build e entrega",
            )
        )
    for name, job in doc.items():
        if not isinstance(job, dict) or str(name).startswith("."):
            continue
        if DEPLOY_WORD.search(str(name)) or "prod" in str(job.get("environment", "")):
            manual = job.get("when") == "manual" or any(
                isinstance(rule, dict) and rule.get("when") == "manual"
                for rule in job.get("rules", []) or []
            )
            if "prod" in str(name).lower() + str(job.get("environment", "")).lower() and not manual:
                found.append(
                    Finding(
                        "prod-deploy-automatic",
                        Severity.MEDIUM,
                        item.path,
                        _line(content, f"{name}:"),
                        f"Entrega em producao `{name}` sem aprovacao manual",
                        "Usar `when: manual` ou ambiente protegido com aprovadores",
                    )
                )
    return found


def review(files: tuple[SnapshotFile, ...]) -> tuple[list[str], list[Finding]]:
    scoped = [item for item in files if is_pipeline(item.path)]
    findings: list[Finding] = []
    for item in scoped:
        findings += _line_rules(item)
        try:
            doc = yaml.safe_load(item.content)
        except yaml.YAMLError:
            findings.append(
                Finding(
                    "invalid-yaml",
                    Severity.HIGH,
                    item.path,
                    1,
                    "YAML invalido",
                    "Corrigir a sintaxe; o CI nao vai rodar",
                )
            )
            continue
        if not isinstance(doc, dict):
            continue
        findings += (
            _gitlab(item, doc) if item.path.endswith(".gitlab-ci.yml") else _github(item, doc)
        )
    return [item.path for item in scoped], findings

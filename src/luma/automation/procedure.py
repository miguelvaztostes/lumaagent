"""Runbook and Ansible playbook drafts from a closed catalog of safe steps.

The model and the user never write free shell. A procedure is a list of typed steps with
validated parameters; every step maps to a fixed Ansible module task and a manual command
for the runbook. Playbooks run one host at a time, stop on the first failure and are meant
to be tried with ``--check --diff`` first. Luma never runs them.
"""

from enum import StrEnum
from typing import Annotated, Literal

import yaml
from pydantic import Field, field_validator, model_validator

from luma.domain.base import DomainModel

Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.@-]{1,64}$")]
Title = Annotated[str, Field(min_length=3, max_length=120)]
PROTECTED = (
    "/",
    "/etc",
    "/usr",
    "/bin",
    "/sbin",
    "/boot",
    "/lib",
    "/lib64",
    "/var/lib",
    "/root",
    "/home",
    "/proc",
    "/sys",
    "/dev",
)


class StepKind(StrEnum):
    CHECK_SERVICE = "check_service"
    RESTART_SERVICE = "restart_service"
    CHECK_HTTP = "check_http"
    CHECK_DISK = "check_disk"
    CLEAN_OLD_FILES = "clean_old_files"
    WAIT_PORT = "wait_port"


class CheckService(DomainModel):
    kind: Literal[StepKind.CHECK_SERVICE] = StepKind.CHECK_SERVICE
    service: Name


class RestartService(DomainModel):
    kind: Literal[StepKind.RESTART_SERVICE] = StepKind.RESTART_SERVICE
    service: Name


class CheckHttp(DomainModel):
    kind: Literal[StepKind.CHECK_HTTP] = StepKind.CHECK_HTTP
    path: Annotated[str, Field(pattern=r"^/[A-Za-z0-9_./-]{0,120}$")] = "/health"
    port: Annotated[int, Field(ge=1, le=65535)] = 80
    status: Annotated[int, Field(ge=100, le=599)] = 200


class CheckDisk(DomainModel):
    kind: Literal[StepKind.CHECK_DISK] = StepKind.CHECK_DISK
    mount: Annotated[str, Field(pattern=r"^/[A-Za-z0-9_./-]{0,120}$")] = "/"
    max_percent: Annotated[int, Field(ge=50, le=99)] = 90


class CleanOldFiles(DomainModel):
    kind: Literal[StepKind.CLEAN_OLD_FILES] = StepKind.CLEAN_OLD_FILES
    path: Annotated[str, Field(pattern=r"^/[A-Za-z0-9_./-]{1,120}$")]
    pattern: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.*-]{1,40}$")] = "*.log"
    older_than_days: Annotated[int, Field(ge=1, le=365)] = 7

    @field_validator("path")
    @classmethod
    def _not_protected(cls, value: str) -> str:
        clean = value.rstrip("/") or "/"
        if ".." in clean.split("/") or clean in PROTECTED:
            raise ValueError("path is protected; choose an application directory")
        return clean

    @field_validator("pattern")
    @classmethod
    def _not_everything(cls, value: str) -> str:
        if value.strip("*.") == "":
            raise ValueError("pattern must name a file type, not everything")
        return value


class WaitPort(DomainModel):
    kind: Literal[StepKind.WAIT_PORT] = StepKind.WAIT_PORT
    port: Annotated[int, Field(ge=1, le=65535)]
    timeout_seconds: Annotated[int, Field(ge=5, le=600)] = 60


Step = Annotated[
    CheckService | RestartService | CheckHttp | CheckDisk | CleanOldFiles | WaitPort,
    Field(discriminator="kind"),
]
CHANGES = (StepKind.RESTART_SERVICE, StepKind.CLEAN_OLD_FILES)


class Procedure(DomainModel):
    title: Title
    trigger: Annotated[str, Field(min_length=3, max_length=200)]
    steps: Annotated[tuple[Step, ...], Field(min_length=1, max_length=20)]
    escalate_to: Annotated[str, Field(min_length=2, max_length=80)] = "time de plantao"

    @model_validator(mode="after")
    def _verify_after_change(self) -> "Procedure":
        kinds = [step.kind for step in self.steps]
        changes = [index for index, kind in enumerate(kinds) if kind in CHANGES]
        if changes and all(kind in CHANGES for kind in kinds[changes[-1] :]):
            raise ValueError("add a check step after the last change to verify it worked")
        return self


def _manual(step: Step) -> str:
    match step:
        case CheckService():
            return f"systemctl status {step.service} --no-pager"
        case RestartService():
            return f"sudo systemctl restart {step.service}"
        case CheckHttp():
            return (
                f"curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{step.port}{step.path}"
            )
        case CheckDisk():
            return f"df -h {step.mount}"
        case CleanOldFiles():
            return (
                f"find {step.path} -type f -name '{step.pattern}' -mtime +{step.older_than_days}"
                " -print   # confira a lista; so depois troque -print por -delete"
            )
        case WaitPort():
            return f"ss -ltn 'sport = :{step.port}'"
    raise AssertionError(step)


def _describe(step: Step) -> str:
    match step:
        case CheckService():
            return f"Conferir se o servico `{step.service}` esta ativo"
        case RestartService():
            return f"Reiniciar o servico `{step.service}` (muda o sistema)"
        case CheckHttp():
            return f"Conferir HTTP {step.status} em `:{step.port}{step.path}`"
        case CheckDisk():
            return f"Conferir uso de disco em `{step.mount}` abaixo de {step.max_percent}%"
        case CleanOldFiles():
            return (
                f"Apagar `{step.pattern}` com mais de {step.older_than_days} dias em "
                f"`{step.path}` (muda o sistema)"
            )
        case WaitPort():
            return f"Esperar a porta {step.port} abrir (ate {step.timeout_seconds}s)"
    raise AssertionError(step)


def runbook(procedure: Procedure) -> str:
    lines = [
        f"# Runbook: {procedure.title}",
        "",
        "> Rascunho da Luma para revisao. Execute manualmente algumas vezes antes de automatizar.",
        "",
        "## Quando usar",
        "",
        f"Alerta ou sintoma: {procedure.trigger}",
        "",
        "## Antes de comecar",
        "",
        "- Confirme o host afetado e se ha incidente aberto.",
        "- Avise no canal do incidente que vai executar este runbook.",
        "",
        "## Passos",
        "",
    ]
    for index, step in enumerate(procedure.steps, start=1):
        lines += [
            f"{index}. {_describe(step)}",
            "",
            "   ```bash",
            f"   {_manual(step)}",
            "   ```",
            "",
        ]
    lines += [
        "## Se nao resolver",
        "",
        f"Pare e escale para: {procedure.escalate_to}. Registre o que foi feito no feedback da",
        "investigacao na Luma, para alimentar o inventario de toil.",
        "",
    ]
    return "\n".join(lines)


def _task(index: int, step: Step) -> list[dict[str, object]]:
    name = f"{index}. {_describe(step)}".replace("`", "")
    match step:
        case CheckService():
            return [
                {"name": name, "ansible.builtin.service_facts": {}},
                {
                    "name": f"{index}. Validar estado de {step.service}",
                    "ansible.builtin.assert": {
                        "that": [
                            f"ansible_facts.services['{step.service}.service'] is defined",
                            f"ansible_facts.services['{step.service}.service'].state == 'running'",
                        ],
                        "fail_msg": f"{step.service} nao esta rodando",
                    },
                },
            ]
        case RestartService():
            return [
                {
                    "name": name,
                    "ansible.builtin.systemd_service": {"name": step.service, "state": "restarted"},
                }
            ]
        case CheckHttp():
            return [
                {
                    "name": name,
                    "ansible.builtin.uri": {
                        "url": f"http://127.0.0.1:{step.port}{step.path}",
                        "status_code": step.status,
                        "timeout": 10,
                    },
                    "register": f"http_check_{index}",
                    "retries": 5,
                    "delay": 6,
                    "until": f"http_check_{index}.status == {step.status}",
                    "check_mode": False,
                }
            ]
        case CheckDisk():
            return [
                {
                    "name": name,
                    "ansible.builtin.assert": {
                        "that": [
                            "(item.size_total - item.size_available) / item.size_total * 100 "
                            f"< {step.max_percent}"
                        ],
                        "fail_msg": f"{step.mount} acima de {step.max_percent}%",
                    },
                    "loop": (
                        "{{ ansible_facts.mounts | selectattr('mount', 'equalto', "
                        f"'{step.mount}') | list }}}}"
                    ),
                }
            ]
        case CleanOldFiles():
            return [
                {
                    "name": f"{index}. Listar {step.pattern} antigos em {step.path}",
                    "ansible.builtin.find": {
                        "paths": step.path,
                        "patterns": step.pattern,
                        "age": f"{step.older_than_days}d",
                        "file_type": "file",
                        "recurse": False,
                    },
                    "register": f"old_files_{index}",
                },
                {
                    "name": name,
                    "ansible.builtin.file": {"path": "{{ item.path }}", "state": "absent"},
                    "loop": f"{{{{ old_files_{index}.files }}}}",
                    "loop_control": {"label": "{{ item.path }}"},
                },
            ]
        case WaitPort():
            return [
                {
                    "name": name,
                    "ansible.builtin.wait_for": {
                        "port": step.port,
                        "host": "127.0.0.1",
                        "timeout": step.timeout_seconds,
                    },
                    "check_mode": False,
                }
            ]
    raise AssertionError(step)


def playbook(procedure: Procedure) -> str:
    tasks: list[dict[str, object]] = [
        {
            "name": "Exigir hosts explicitos",
            "ansible.builtin.assert": {
                "that": ["target_hosts is defined", "target_hosts not in ['all', '*']"],
                "fail_msg": "informe -e target_hosts=<host ou grupo>; 'all' nao e aceito",
            },
            "run_once": True,
            "delegate_to": "localhost",
        }
    ]
    needs_facts = any(isinstance(s, CheckDisk) for s in procedure.steps)
    for index, step in enumerate(procedure.steps, start=1):
        tasks += _task(index, step)
    play = {
        "name": procedure.title,
        "hosts": "{{ target_hosts }}",
        "become": True,
        "gather_facts": needs_facts,
        "serial": 1,
        "max_fail_percentage": 0,
        "any_errors_fatal": True,
        "tasks": tasks,
    }
    header = (
        "# Rascunho gerado pela Luma. A Luma nunca executa playbooks.\n"
        f"# Gatilho: {procedure.trigger.replace(chr(10), ' ')[:200]}\n"
        "# Teste primeiro: ansible-playbook playbook.yml -e target_hosts=<host> --check --diff\n"
        "# Segredos so via ansible-vault ou variaveis de ambiente; nunca no arquivo.\n"
    )
    return header + yaml.safe_dump([play], sort_keys=False, allow_unicode=True, width=120)

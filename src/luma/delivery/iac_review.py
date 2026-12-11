"""Rule-based review of Terraform and Ansible files.

Terraform is read line by line with the current block tracked by brace depth; this is not
a full HCL parser, so findings point at lines for a person to confirm.
"""

import re
from typing import Any

import yaml

from luma.delivery.findings import Finding, Severity
from luma.discovery.snapshot import SnapshotFile
from luma.modes.secrets import find_secrets

BLOCK = re.compile(r'^\s*(resource|data|module|terraform|provider|backend)\b\s*("([^"]+)")?')
OPEN_WORLD = re.compile(r'"0\.0\.0\.0/0"|"::/0"')
NETWORK_BLOCKS = ("security_group", "firewall", "security_list", "security_rule")
WEB_PORT = re.compile(r"^\s*(from_port|to_port|port)\s*=\s*(80|443)\b")
TF_LINE_RULES: tuple[tuple[str, Severity, re.Pattern[str], str, str], ...] = (
    (
        "public-acl",
        Severity.HIGH,
        re.compile(r'acl\s*=\s*"public-read(-write)?"'),
        "Bucket com ACL publica",
        "Remover a ACL publica e bloquear acesso publico na conta",
    ),
    (
        "unencrypted-storage",
        Severity.HIGH,
        re.compile(r"\b(encrypted|storage_encrypted|encryption_enabled)\s*=\s*false"),
        "Armazenamento sem criptografia",
        "Ativar criptografia em repouso",
    ),
    (
        "publicly-accessible",
        Severity.HIGH,
        re.compile(r"\bpublicly_accessible\s*=\s*true"),
        "Banco acessivel pela internet",
        "Deixar em rede privada e acessar por bastion ou VPN",
    ),
    (
        "wildcard-iam",
        Severity.HIGH,
        re.compile(r'"Action"\s*:\s*"\*"|actions\s*=\s*\[\s*"\*"\s*\]'),
        "Politica IAM com todas as acoes",
        "Listar so as acoes necessarias (menor privilegio)",
    ),
    (
        "no-deletion-protection",
        Severity.MEDIUM,
        re.compile(r"\bdeletion_protection\s*=\s*false"),
        "Recurso sem protecao contra exclusao",
        "Ativar `deletion_protection` em producao",
    ),
    (
        "skip-final-snapshot",
        Severity.MEDIUM,
        re.compile(r"\bskip_final_snapshot\s*=\s*true"),
        "Banco apagado sem snapshot final",
        "Desativar `skip_final_snapshot` em producao",
    ),
    (
        "azure-public-network",
        Severity.HIGH,
        re.compile(r"\bpublic_network_access_enabled\s*=\s*true"),
        "Recurso Azure aceitando acesso pela rede publica",
        "Usar `public_network_access_enabled = false` e Private Endpoint",
    ),
    (
        "azure-public-blob",
        Severity.HIGH,
        re.compile(r"\ballow_nested_items_to_be_public\s*=\s*true"),
        "Storage Azure permite blobs publicos",
        "Usar `allow_nested_items_to_be_public = false`",
    ),
    (
        "azure-http-allowed",
        Severity.HIGH,
        re.compile(r"\b(https_traffic_only_enabled|enable_https_traffic_only)\s*=\s*false"),
        "Storage Azure aceita HTTP sem TLS",
        "Exigir HTTPS (`https_traffic_only_enabled = true`)",
    ),
    (
        "old-tls",
        Severity.MEDIUM,
        re.compile(r'\bmin(imum)?_tls_version\s*=\s*"(TLS1_0|TLS1_1|1\.0|1\.1)"'),
        "Versao de TLS antiga permitida",
        "Exigir TLS 1.2 ou superior",
    ),
    (
        "azure-nsg-any-source",
        Severity.MEDIUM,
        re.compile(r'\bsource_address_prefix\s*=\s*"(\*|Internet|0\.0\.0\.0/0)"'),
        "Regra de NSG aceita qualquer origem",
        "Confirmar que e porta web; senao restringir a faixas conhecidas ou VPN",
    ),
    (
        "oci-public-bucket",
        Severity.HIGH,
        re.compile(r'\baccess_type\s*=\s*"Object(Read|ReadWithoutList)"'),
        "Bucket OCI publico",
        'Usar `access_type = "NoPublicAccess"` e pre-authenticated requests com prazo',
    ),
    (
        "public-iam-member",
        Severity.HIGH,
        re.compile(r'"(allUsers|allAuthenticatedUsers)"'),
        "Permissao concedida a qualquer pessoa na internet",
        "Conceder so a contas e grupos conhecidos",
    ),
)
ANSIBLE_LINE_RULES: tuple[tuple[str, Severity, re.Pattern[str], str, str], ...] = (
    (
        "tls-unverified",
        Severity.HIGH,
        re.compile(r"\bvalidate_certs\s*:\s*(no|false)\b", re.IGNORECASE),
        "Certificado TLS nao validado",
        "Validar certificados; usar CA interna se preciso",
    ),
    (
        "errors-ignored",
        Severity.MEDIUM,
        re.compile(r"\bignore_errors\s*:\s*(yes|true)\b", re.IGNORECASE),
        "Erro de tarefa ignorado",
        "Tratar a falha com `failed_when` ou `block/rescue`",
    ),
    (
        "hosts-all",
        Severity.MEDIUM,
        re.compile(r"^\s*-?\s*hosts\s*:\s*['\"]?all['\"]?\s*$"),
        "Play em todos os hosts",
        "Usar grupo explicito ou variavel `target_hosts`",
    ),
    (
        "raw-shell",
        Severity.LOW,
        re.compile(r"^\s*-?\s*(ansible\.builtin\.)?(shell|command|raw)\s*:"),
        "Comando livre em vez de modulo",
        "Preferir o modulo idempotente equivalente",
    ),
    (
        "pipe-to-shell",
        Severity.HIGH,
        re.compile(r"(curl|wget)[^|\n]*\|\s*(sudo\s+)?(ba|z)?sh\b"),
        "Script baixado e executado direto no shell",
        "Baixar, conferir checksum e usar modulo",
    ),
)


def is_terraform(path: str) -> bool:
    return path.endswith((".tf", ".tfvars"))


def is_ansible(path: str, content: str) -> bool:
    if not path.endswith((".yml", ".yaml")) or path.startswith(".github/"):
        return False
    parts = path.split("/")
    if any(p in ("playbooks", "roles", "ansible") for p in parts):
        return True
    return bool(re.search(r"^\s*-?\s*hosts\s*:", content, re.MULTILINE))


def _secrets(item: SnapshotFile) -> list[Finding]:
    return [
        Finding(
            "secret-literal",
            Severity.HIGH,
            item.path,
            secret.line,
            f"Valor com cara de segredo ({secret.rule})",
            "Usar cofre (Vault, ansible-vault, secret manager) e trocar a credencial",
        )
        for secret in find_secrets(item.content)
    ]


def _terraform(item: SnapshotFile) -> list[Finding]:
    found = _secrets(item)
    depth = 0
    block = ""
    open_world_line = 0
    web_only = False
    for number, text in enumerate(item.content.splitlines(), start=1):
        code = text.split("#", 1)[0]
        if depth == 0:
            match = BLOCK.match(code)
            if match:
                block = f"{match.group(1)}:{match.group(3) or ''}"
                open_world_line, web_only = 0, False
        if OPEN_WORLD.search(code):
            open_world_line = number
        if WEB_PORT.match(code):
            web_only = True
        for rule, severity, pattern, message, fix in TF_LINE_RULES:
            if pattern.search(code):
                found.append(Finding(rule, severity, item.path, number, message, fix))
        depth += code.count("{") - code.count("}")
        if depth == 0 and block:
            if open_world_line and not web_only and any(k in block for k in NETWORK_BLOCKS):
                found.append(
                    Finding(
                        "open-to-world",
                        Severity.HIGH,
                        item.path,
                        open_world_line,
                        "Regra aberta para a internet em porta que nao e web",
                        "Restringir a origem a faixas conhecidas ou VPN",
                    )
                )
            block = ""
    return found


def _terraform_project(files: list[SnapshotFile]) -> list[Finding]:
    if not files:
        return []
    joined = "\n".join(item.content for item in files)
    found: list[Finding] = []
    first = files[0].path
    if "required_version" not in joined:
        found.append(
            Finding(
                "terraform-version-unpinned",
                Severity.MEDIUM,
                first,
                1,
                "Versao do Terraform nao fixada",
                "Declarar `required_version` no bloco `terraform`",
            )
        )
    if "required_providers" not in joined:
        found.append(
            Finding(
                "providers-unpinned",
                Severity.MEDIUM,
                first,
                1,
                "Versoes dos providers nao fixadas",
                "Declarar `required_providers` com `version` e versionar o lock file",
            )
        )
    if not re.search(r'^\s*backend\s+"', joined, re.MULTILINE) and "cloud {" not in joined:
        found.append(
            Finding(
                "local-state",
                Severity.MEDIUM,
                first,
                1,
                "Estado local: sem trava nem historico compartilhado",
                "Usar backend remoto com trava e criptografia",
            )
        )
    return found


def _ansible(item: SnapshotFile) -> list[Finding]:
    found = _secrets(item)
    for number, text in enumerate(item.content.splitlines(), start=1):
        for rule, severity, pattern, message, fix in ANSIBLE_LINE_RULES:
            if pattern.search(text):
                found.append(Finding(rule, severity, item.path, number, message, fix))
    try:
        doc: Any = yaml.safe_load(item.content)
    except yaml.YAMLError:
        found.append(
            Finding(
                "invalid-yaml", Severity.HIGH, item.path, 1, "YAML invalido", "Corrigir a sintaxe"
            )
        )
    else:
        plays = doc if isinstance(doc, list) else []
        for play in plays:
            if isinstance(play, dict) and "hosts" in play and "serial" not in play:
                found.append(
                    Finding(
                        "no-serial",
                        Severity.LOW,
                        item.path,
                        1,
                        "Play muda todos os hosts de uma vez",
                        "Usar `serial` e `max_fail_percentage` para mudar em lotes",
                    )
                )
    return found


def review(files: tuple[SnapshotFile, ...]) -> tuple[list[str], list[Finding]]:
    terraform = [item for item in files if is_terraform(item.path)]
    ansible = [item for item in files if is_ansible(item.path, item.content)]
    findings: list[Finding] = []
    for item in terraform:
        findings += _terraform(item)
    findings += _terraform_project([i for i in terraform if i.path.endswith(".tf")])
    for item in ansible:
        findings += _ansible(item)
    return [item.path for item in terraform + ansible], findings

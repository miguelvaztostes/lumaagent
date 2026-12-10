"""Refuse artifacts that carry literal secrets.

Generated configuration must point to secrets (``{{ vault_x }}``, ``${VAR}``, ``env:X``,
``!vault``, ``lookup(...)``, ``secretKeyRef``) and never embed them. A finding names the line and
the rule, never the value.
"""

import re
from dataclasses import dataclass

_KNOWN_TOKENS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("gitlab_token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("llm_api_key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("url_credentials", re.compile(r"[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]{3,}@")),
)

_ASSIGNMENT = re.compile(
    r"""(?ix)
    (?P<key>[A-Za-z0-9_.-]*(?:password|passwd|secret|token|api[_-]?key|private[_-]?key|
        access[_-]?key|client[_-]?secret|credential)s?)
    ["']?\s*[:=]\s*
    (?P<value>"[^"]*"|'[^']*'|[^\s#,]+)
    """
)

_REFERENCE = re.compile(
    r"""(?x)
    ^(?:
        \{\{.*\}\}            # jinja / ansible / helm
      | \$\{.*\}              # shell, terraform, compose
      | \$[A-Z_][A-Z0-9_]*    # $VAR
      | env:[A-Z_][A-Z0-9_]*  # luma refs
      | vault:.*
      | !vault.*
      | lookup\(.*\)
      | var\.[a-z0-9_]+       # terraform variable
      | data\.[a-z0-9_.]+
      | secretKeyRef.*
      | <[A-Z_ -]+>           # placeholder such as <SET IN VAULT>
      | (?:true|false|null|none|~|\|)$
      | [A-Za-z0-9_]*_(?:file|path|ref|name|id)$
    )
    """
)

_PLACEHOLDERS = frozenset({"", "changeme", "change-me", "redacted", "xxx", "***", "..."})


@dataclass(frozen=True, slots=True)
class SecretFinding:
    line: int
    rule: str


def find_secrets(content: str) -> list[SecretFinding]:
    findings: list[SecretFinding] = []
    for number, line in enumerate(content.splitlines(), start=1):
        for rule, pattern in _KNOWN_TOKENS:
            if pattern.search(line):
                findings.append(SecretFinding(number, rule))
        for match in _ASSIGNMENT.finditer(line):
            value = match.group("value").strip().strip("\"'").strip()
            while value.endswith("}") and value.count("}") > value.count("{"):
                value = value[:-1]  # closing brace of an inline map, not of the value
            if value.lower() in _PLACEHOLDERS or _REFERENCE.match(value):
                continue
            if len(value) >= 6:
                findings.append(SecretFinding(number, "literal_secret"))
    return findings

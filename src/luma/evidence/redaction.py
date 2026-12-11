"""Deterministic masking of secrets and personal data in text that will be persisted, shown to the
model or returned by the API. Conservative by design: false positives are preferred to leaks.

Two layers (ADR 0020):

1. Patterns for well-known secret formats, credential assignments and Brazilian/financial personal
   data (CPF, CNPJ, card numbers that pass the Luhn check).
2. Exact values of the secrets this process holds (connector passwords, tokens, model keys),
   registered at start-up. Whatever a source echoes back, Luma's own credentials never leave.
"""

import re
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from luma.domain import RedactionLevel

MASK = "[REDACTED]"
MIN_KNOWN_SECRET_LENGTH = 12
SECRET_ENV_PREFIXES = (
    "LUMA_CONNECTOR_SECRET_",
    "LUMA_INGEST_SECRET_",
    "LUMA_WORKSPACE_TOKEN",
    "LUMA_REVIEWER_TOKEN",
    "LUMA_METRICS_TOKEN",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
)

_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[^\n]*"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)\bbasic\s+[A-Za-z0-9+/=]{12,}"),
    re.compile(
        r"(?i)\b[a-z0-9_.-]*(pass(?:word|wd)?|pwd|secret|token|api[_-]?key|access[_-]?key|auth|"
        r"credential|private[_-]?key)s?[\"']?\s*[:=]\s*[^\s,;\"']+"
    ),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"(?i)\b(?:AccountKey|SharedAccessKey|sig)=[A-Za-z0-9%+/=]{16,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b"),  # CPF
    re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b"),  # CNPJ
)
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")

_known: frozenset[str] = frozenset()
_known_lock = threading.Lock()


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _mask_card(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    if 13 <= len(digits) <= 19 and _luhn(digits) and len(set(digits)) > 1:
        return MASK
    return match.group(0)


def register_known_secrets(values: Iterable[str]) -> int:
    """Add exact secret values to scrub everywhere. Short values are ignored (false hits)."""
    global _known
    fresh = {value for value in values if len(value) >= MIN_KNOWN_SECRET_LENGTH}
    with _known_lock:
        _known = _known | frozenset(fresh)
        return len(_known)


def register_secrets_from_environment(environ: Mapping[str, str]) -> int:
    return register_known_secrets(
        value
        for name, value in environ.items()
        if any(name.startswith(prefix) for prefix in SECRET_ENV_PREFIXES)
    )


def clear_known_secrets() -> None:
    global _known
    with _known_lock:
        _known = frozenset()


@dataclass(frozen=True, slots=True)
class Redacted:
    text: str
    level: RedactionLevel


def redact(text: str) -> Redacted:
    masked = text
    for secret in sorted(_known, key=len, reverse=True):
        if secret in masked:
            masked = masked.replace(secret, MASK)
    for pattern in _PATTERNS:
        masked = pattern.sub(MASK, masked)
    masked = _CARD.sub(_mask_card, masked)
    level = RedactionLevel.NONE if masked == text else RedactionLevel.MASKED
    return Redacted(masked, level)


def combine(*levels: RedactionLevel) -> RedactionLevel:
    order = [RedactionLevel.NONE, RedactionLevel.MASKED, RedactionLevel.DROPPED]
    return max(levels, key=order.index, default=RedactionLevel.NONE)

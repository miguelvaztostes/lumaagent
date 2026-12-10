"""Deterministic masking of secrets and personal data in text that will be persisted or shown
to the model. Conservative by design: false positives are preferred to leaks."""

import re
from dataclasses import dataclass

from luma.domain import RedactionLevel

MASK = "[REDACTED]"

_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(
        r"(?i)\b(pass(?:word|wd)?|pwd|secret|token|api[_-]?key|access[_-]?key|auth)"
        r"\s*[:=]\s*[^\s,;\"']+"
    ),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
)


@dataclass(frozen=True, slots=True)
class Redacted:
    text: str
    level: RedactionLevel


def redact(text: str) -> Redacted:
    masked = text
    for pattern in _PATTERNS:
        masked = pattern.sub(MASK, masked)
    level = RedactionLevel.NONE if masked == text else RedactionLevel.MASKED
    return Redacted(masked, level)


def combine(*levels: RedactionLevel) -> RedactionLevel:
    order = [RedactionLevel.NONE, RedactionLevel.MASKED, RedactionLevel.DROPPED]
    return max(levels, key=order.index, default=RedactionLevel.NONE)

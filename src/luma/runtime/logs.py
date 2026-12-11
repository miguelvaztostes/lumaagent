"""Process logging for API and worker: one JSON object per line, secrets masked.

Masking is a last line of defence. Code must still never log secrets; this filter catches
mistakes such as an exception message that carries an Authorization header.
"""

import json
import logging
import os
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

MASK = "[redacted]"
_HANDLER_NAME = "luma"
_PATTERNS = (
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)\b(authorization|x-luma-signature)\s*[:=]\s*\S+"),
    re.compile(
        r"(?i)\b(token|secret|password|passwd|api[_-]?key)\s*[:=]\s*[\"']?[^\s\"',;]{4,}[\"']?"
    ),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}"),
    re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^\s:/]+:[^\s@]+@"),
)


def redact(text: str) -> str:
    for pattern in _PATTERNS:
        text = pattern.sub(_replacement, text)
    return text


def _replacement(match: re.Match[str]) -> str:
    if match.group(0).startswith("postgres"):
        return match.group(0).split("://", 1)[0] + "://" + MASK + "@"
    if match.lastindex:
        return f"{match.group(1)}={MASK}"
    return MASK


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        cleaned = redact(message)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        if record.exc_info and record.exc_info[1] is not None:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True


def _request_id() -> str | None:
    from luma.telemetry.http import REQUEST_ID

    return REQUEST_ID.get()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = _request_id()
        if request_id:
            entry["request_id"] = request_id
        if record.exc_text:
            entry["exception"] = record.exc_text
        elif record.exc_info:
            entry["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(entry, ensure_ascii=False)


def configure_logging(environ: Mapping[str, str] | None = None) -> None:
    """``LUMA_LOG_FORMAT=json|text`` (default json) and ``LUMA_LOG_LEVEL`` (default INFO)."""
    source = os.environ if environ is None else environ
    handler = logging.StreamHandler()
    if source.get("LUMA_LOG_FORMAT", "json").lower() == "text":
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    else:
        handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactingFilter())
    handler.set_name(_HANDLER_NAME)
    root = logging.getLogger()
    for existing in list(root.handlers):
        if existing.get_name() == _HANDLER_NAME:  # idempotent; leave other handlers alone
            root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(source.get("LUMA_LOG_LEVEL", "INFO").upper())
    # httpx logs full request lines at INFO; keep it quiet unless debugging.
    logging.getLogger("httpx").setLevel(logging.WARNING)

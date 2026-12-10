"""Structured log sinks for audit records and model traces.

Both record types are already sanitized at the source (fingerprints, sizes, outcomes; never raw
arguments, prompts or outputs), so writing them as JSON lines is safe.
"""

import json
import logging
from dataclasses import asdict

from luma.audit import ToolAuditRecord
from luma.models.guard import ModelTrace

AUDIT_LOGGER = logging.getLogger("luma.audit")
TRACE_LOGGER = logging.getLogger("luma.model")


class LoggingAuditSink:
    def record(self, entry: ToolAuditRecord) -> None:
        AUDIT_LOGGER.info(entry.model_dump_json())


class LoggingTraceSink:
    def record(self, trace: ModelTrace) -> None:
        TRACE_LOGGER.info(json.dumps(asdict(trace), default=str, sort_keys=True))

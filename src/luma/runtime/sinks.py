"""Structured log sinks for audit records and model traces.

Both record types are already sanitized at the source (fingerprints, sizes, outcomes; never raw
arguments, prompts or outputs), so writing them as JSON lines is safe.
"""

import json
import logging
from dataclasses import asdict

from luma.audit import ToolAuditRecord
from luma.models.guard import ModelTrace
from luma.telemetry import observe_model, observe_tool

AUDIT_LOGGER = logging.getLogger("luma.audit")
TRACE_LOGGER = logging.getLogger("luma.model")


class LoggingAuditSink:
    def record(self, entry: ToolAuditRecord) -> None:
        AUDIT_LOGGER.info(entry.model_dump_json())
        outcome = "denied" if not entry.allowed else (entry.result_status or "unknown")
        observe_tool(entry.tool, outcome, entry.duration_ms)


class LoggingTraceSink:
    def record(self, trace: ModelTrace) -> None:
        TRACE_LOGGER.info(json.dumps(asdict(trace), default=str, sort_keys=True))
        observe_model(
            trace.model, trace.outcome, trace.input_tokens, trace.output_tokens, trace.latency_ms
        )

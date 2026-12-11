"""Self-observability of the agent: Prometheus metrics and request correlation.

Labels never carry tenant ids, subjects, resource names, prompts or arguments: only bounded,
non-sensitive values (route templates, status codes, outcomes, tool names).
"""

from luma.telemetry.metrics import (
    REGISTRY,
    observe_http,
    observe_ingest,
    observe_investigation,
    observe_model,
    observe_tool,
    observe_worker_pass,
    render,
)

__all__ = [
    "REGISTRY",
    "observe_http",
    "observe_ingest",
    "observe_investigation",
    "observe_model",
    "observe_tool",
    "observe_worker_pass",
    "render",
]

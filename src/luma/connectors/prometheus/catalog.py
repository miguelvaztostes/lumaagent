"""Server-side PromQL templates.

The model only names a catalog key. The server substitutes a single label matcher, built from the
resource's registered ``external_id`` and escaped as a PromQL string literal. No other text from a
request ever reaches PromQL.
"""

import re
from dataclasses import dataclass

SELECTOR = "__LUMA_SELECTOR__"
TARGET_LABEL = "instance"
SAFE_EXTERNAL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-\[\]]{0,252}$")


@dataclass(frozen=True)
class MetricTemplate:
    promql: str
    unit: str
    scale: float = 1.0


DEFAULT_METRIC_CATALOG: dict[str, MetricTemplate] = {
    "cpu.util": MetricTemplate(
        f'100 * (1 - avg(rate(node_cpu_seconds_total{{mode="idle",{SELECTOR}}}[5m])))',
        "percent",
    ),
    "cpu.load1": MetricTemplate(f"node_load1{{{SELECTOR}}}", "load"),
    "mem.util": MetricTemplate(
        f"1 - node_memory_MemAvailable_bytes{{{SELECTOR}}}"
        f" / node_memory_MemTotal_bytes{{{SELECTOR}}}",
        "percent",
        scale=100.0,
    ),
    "disk.root.used_pct": MetricTemplate(
        f'1 - node_filesystem_avail_bytes{{mountpoint="/",{SELECTOR}}}'
        f' / node_filesystem_size_bytes{{mountpoint="/",{SELECTOR}}}',
        "percent",
        scale=100.0,
    ),
    "agent.available": MetricTemplate(f"up{{{SELECTOR}}}", "bool"),
    "http.error_ratio": MetricTemplate(
        f'sum(rate(http_requests_total{{code=~"5..",{SELECTOR}}}[5m]))'
        f" / sum(rate(http_requests_total{{{SELECTOR}}}[5m]))",
        "percent",
        scale=100.0,
    ),
    "http.latency.p95": MetricTemplate(
        "histogram_quantile(0.95, sum by (le) "
        f"(rate(http_request_duration_seconds_bucket{{{SELECTOR}}}[5m])))",
        "seconds",
    ),
}


def promql_string(value: str) -> str:
    """Quote a value as a PromQL double-quoted string literal."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def selector_for(external_id: str) -> str:
    if not SAFE_EXTERNAL_ID.fullmatch(external_id):
        raise ValueError("external_id is not a safe prometheus instance value")
    return f"{TARGET_LABEL}={promql_string(external_id)}"


def render(template: MetricTemplate | str, external_id: str) -> str:
    text = template.promql if isinstance(template, MetricTemplate) else template
    if SELECTOR not in text:
        raise ValueError("template must be scoped to the target")
    return text.replace(SELECTOR, selector_for(external_id))

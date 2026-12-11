"""Prometheus metrics. Observing a metric never raises into the caller."""

import logging
import time
from collections.abc import Callable

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST

LOGGER = logging.getLogger("luma.telemetry")
REGISTRY = CollectorRegistry(auto_describe=True)
CONTENT_TYPE = CONTENT_TYPE_LATEST

HTTP_REQUESTS = Counter(
    "luma_http_requests_total",
    "HTTP requests by route template and status code.",
    ["method", "route", "status"],
    registry=REGISTRY,
)
HTTP_LATENCY = Histogram(
    "luma_http_request_duration_seconds",
    "HTTP request duration by route template.",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
    registry=REGISTRY,
)
INGEST = Counter(
    "luma_ingest_events_total",
    "Webhook events by result (accepted, duplicate, rejected).",
    ["result"],
    registry=REGISTRY,
)
MODEL_CALLS = Counter(
    "luma_model_calls_total",
    "Model calls by outcome (ok, timeout, unavailable, invalid_output, refused, ...).",
    ["model", "outcome"],
    registry=REGISTRY,
)
MODEL_TOKENS = Counter(
    "luma_model_tokens_total",
    "Model tokens by direction (input, output).",
    ["model", "direction"],
    registry=REGISTRY,
)
MODEL_LATENCY = Histogram(
    "luma_model_latency_seconds",
    "Model call latency.",
    ["model"],
    buckets=(0.5, 1, 2, 5, 10, 20, 40, 60, 120),
    registry=REGISTRY,
)
TOOL_CALLS = Counter(
    "luma_tool_calls_total",
    "Tool calls through the broker by tool and outcome (denied or the result status).",
    ["tool", "outcome"],
    registry=REGISTRY,
)
TOOL_LATENCY = Histogram(
    "luma_tool_duration_seconds",
    "Tool call duration.",
    ["tool"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
    registry=REGISTRY,
)
INVESTIGATIONS = Counter(
    "luma_investigations_finished_total",
    "Investigations finished by the worker, by final state.",
    ["state"],
    registry=REGISTRY,
)
WORKER_PASSES = Counter("luma_worker_passes_total", "Worker polling passes.", registry=REGISTRY)
WORKER_LAST_PASS = Gauge(
    "luma_worker_last_pass_timestamp_seconds",
    "Unix time of the last worker pass; alert when it stops moving.",
    registry=REGISTRY,
)


def _safe(action: Callable[[], None]) -> None:
    try:
        action()
    except Exception as error:  # metrics must never break the request or the worker
        LOGGER.warning("metric not recorded: %s", type(error).__name__)


def _label(value: str, limit: int = 64) -> str:
    return value[:limit] if value else "unknown"


def observe_http(method: str, route: str, status: int, seconds: float) -> None:
    def act() -> None:
        HTTP_REQUESTS.labels(method, route, str(status)).inc()
        HTTP_LATENCY.labels(method, route).observe(seconds)

    _safe(act)


def observe_ingest(result: str) -> None:
    _safe(lambda: INGEST.labels(_label(result, 16)).inc())


def observe_model(model: str, outcome: str, input_tokens: int, output_tokens: int, ms: int) -> None:
    def act() -> None:
        name = _label(model)
        MODEL_CALLS.labels(name, _label(outcome, 32)).inc()
        MODEL_TOKENS.labels(name, "input").inc(max(0, input_tokens))
        MODEL_TOKENS.labels(name, "output").inc(max(0, output_tokens))
        if outcome == "ok":
            MODEL_LATENCY.labels(name).observe(max(0, ms) / 1000)

    _safe(act)


def observe_tool(tool: str, outcome: str, ms: int) -> None:
    def act() -> None:
        TOOL_CALLS.labels(_label(tool), _label(outcome, 32)).inc()
        TOOL_LATENCY.labels(_label(tool)).observe(max(0, ms) / 1000)

    _safe(act)


def observe_investigation(state: str) -> None:
    _safe(lambda: INVESTIGATIONS.labels(_label(state, 32)).inc())


def observe_worker_pass() -> None:
    def act() -> None:
        WORKER_PASSES.inc()
        WORKER_LAST_PASS.set(time.time())

    _safe(act)


def render() -> bytes:
    return generate_latest(REGISTRY)

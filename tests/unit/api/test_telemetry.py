"""Self-observability: request ids, access log, Prometheus metrics behind a token."""

import json
import logging
import threading
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from luma.api.app import create_app
from luma.runtime.logs import JsonFormatter
from luma.runtime.sinks import LoggingTraceSink
from luma.telemetry import observe_tool, render
from luma.workers.service import run_forever

METRICS_TOKEN = "m" * 40


def test_request_id_is_returned_and_validated() -> None:
    client = TestClient(create_app())
    generated = client.get("/health").headers["x-request-id"]
    assert len(generated) == 32
    kept = client.get("/health", headers={"X-Request-ID": "abc-12345"})
    assert kept.headers["x-request-id"] == "abc-12345"
    replaced = client.get("/health", headers={"X-Request-ID": "bad id\nwith newline"})
    assert replaced.headers["x-request-id"] != "bad id\nwith newline"


def test_access_log_uses_route_template_without_query_or_ids(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = TestClient(create_app())
    secret_id = uuid4()
    with caplog.at_level(logging.INFO, logger="luma.access"):
        client.get(f"/v1/investigations/{secret_id}?token=abc123456789")
    lines = [record.getMessage() for record in caplog.records if record.name == "luma.access"]
    assert lines == ["GET /v1/investigations/{investigation_id} 503 " + lines[0].rsplit(" ", 1)[1]]
    assert str(secret_id) not in lines[0] and "token" not in lines[0]


def test_json_log_carries_request_id() -> None:
    from luma.telemetry.http import REQUEST_ID

    token = REQUEST_ID.set("req-123456")
    try:
        record = logging.LogRecord("luma.x", logging.INFO, __file__, 1, "hello", None, None)
        assert json.loads(JsonFormatter().format(record))["request_id"] == "req-123456"
    finally:
        REQUEST_ID.reset(token)


def test_metrics_endpoint_is_off_without_token_and_requires_bearer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = TestClient(create_app())
    monkeypatch.delenv("LUMA_METRICS_TOKEN", raising=False)
    assert client.get("/metrics").status_code == 404
    monkeypatch.setenv("LUMA_METRICS_TOKEN", "short")
    assert client.get("/metrics").status_code == 404
    monkeypatch.setenv("LUMA_METRICS_TOKEN", METRICS_TOKEN)
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer nope"}).status_code == 401
    client.get("/health")
    ok = client.get("/metrics", headers={"Authorization": f"Bearer {METRICS_TOKEN}"})
    assert ok.status_code == 200
    assert ok.headers["content-type"].startswith("text/plain")
    assert 'luma_http_requests_total{method="GET",route="/health",status="200"}' in ok.text


def test_sinks_and_worker_feed_metrics() -> None:
    from luma.models.guard import ModelTrace

    trace = ModelTrace(
        tenant_id=uuid4(),
        investigation_id=uuid4(),
        model="fake-model@v1",
        instructions_id="x@v1",
        request_sha256="0" * 64,
        input_tokens=120,
        output_tokens=30,
        latency_ms=900,
        attempts=1,
        outcome="ok",
        at=__import__("datetime").datetime.now(__import__("datetime").UTC),
    )
    LoggingTraceSink().record(trace)
    observe_tool("query_metric", "ok", 120)
    text = render().decode()
    assert 'luma_model_calls_total{model="fake-model@v1",outcome="ok"}' in text
    assert 'luma_model_tokens_total{direction="input",model="fake-model@v1"}' in text
    assert 'luma_tool_calls_total{outcome="ok",tool="query_metric"}' in text
    assert str(trace.tenant_id) not in text

    class Idle:
        def drain(self, *_: object, **__: object) -> list[object]:
            return []

    stop = threading.Event()
    run_forever(Idle(), [], stop, poll_seconds=0, on_pass=lambda _: stop.set())  # type: ignore[arg-type]
    assert "luma_worker_passes_total" in render().decode()

"""Long-running worker process: ``python -m luma.workers``.

Environment: ``LUMA_DATABASE_URL`` (app role, RLS enforced), ``LUMA_RUNTIME_CONFIG`` (operator
JSON), ``LUMA_MODEL_*`` (provider), optional ``LUMA_WORKER_ID`` and ``LUMA_WORKER_POLL_SECONDS``.
SIGTERM/SIGINT stop after the current job; a crashed job is retried after its lease expires.
"""

import logging
import os
import signal
import socket
import threading
from collections.abc import Callable, Sequence
from typing import Any
from uuid import UUID

from luma.telemetry import observe_investigation, observe_worker_pass
from luma.workers.investigations import InvestigationWorker

LOGGER = logging.getLogger("luma.worker")
MAX_JOBS_PER_PASS = 20


def run_forever(
    worker: InvestigationWorker,
    tenant_ids: Sequence[UUID],
    stop: threading.Event,
    *,
    poll_seconds: float = 5.0,
    on_pass: Callable[[int], None] | None = None,
) -> int:
    """Drain jobs until ``stop`` is set. Returns how many jobs were processed."""
    processed = 0
    while not stop.is_set():
        try:
            outcomes = worker.drain(tenant_ids, max_jobs=MAX_JOBS_PER_PASS)
        except Exception as error:  # keep the process alive; the lease makes the job retry
            LOGGER.error("worker pass failed: %s", type(error).__name__)
            outcomes = []
        for outcome in outcomes:
            LOGGER.info(
                "job investigation=%s state=%s ran=%s",
                outcome.investigation_id,
                outcome.state.value if outcome.state else None,
                outcome.ran,
            )
        observe_worker_pass()
        for outcome in outcomes:
            if outcome.ran and outcome.state is not None:
                observe_investigation(outcome.state.value)
        processed += len(outcomes)
        if on_pass is not None:
            on_pass(len(outcomes))
        if not outcomes:
            stop.wait(poll_seconds)
    return processed


def main() -> None:  # pragma: no cover - process entrypoint, exercised in the lab
    from luma.runtime import configure_logging

    configure_logging()
    metrics_port = os.getenv("LUMA_WORKER_METRICS_PORT")
    if metrics_port:
        from prometheus_client import start_http_server

        from luma.telemetry import REGISTRY

        # Internal network only (never published); exposes bounded counters, no tenant data.
        start_http_server(int(metrics_port), registry=REGISTRY)
    from luma.persistence import build_engine, build_session_factory
    from luma.runtime import RuntimeConfig, build_runtime

    database_url = os.environ["LUMA_DATABASE_URL"]
    config = RuntimeConfig.load(os.environ["LUMA_RUNTIME_CONFIG"])
    factory = build_session_factory(build_engine(database_url))
    runtime = build_runtime(config, factory)
    worker = InvestigationWorker(
        factory,
        runtime.investigator,
        worker_id=os.getenv("LUMA_WORKER_ID") or socket.gethostname()[:64],
    )
    stop = threading.Event()

    def request_stop(*_: Any) -> None:
        LOGGER.info("stop requested")
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    active = runtime.investigating_tenant_ids
    LOGGER.info(
        "worker started: %d tenant(s) investigating, %d paused",
        len(active),
        len(runtime.tenant_ids) - len(active),
    )
    run_forever(
        worker,
        active,
        stop,
        poll_seconds=float(os.getenv("LUMA_WORKER_POLL_SECONDS", "5")),
    )

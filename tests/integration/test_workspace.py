"""Workspace API on PostgreSQL: roles, tenant isolation, states, timeline, cancel and feedback."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from test_investigator_postgres import NOW, TENANT_A, TENANT_B, investigator, plan, seed, supported

from luma.api.app import create_app
from luma.api.auth import TokenGrant, TokenRegistry, token_digest
from luma.domain import (
    Event,
    EventSeverity,
    EventState,
    InvestigationState,
    Resource,
)
from luma.investigation import PostgresInvestigationStore
from luma.persistence import (
    EventRepository,
    InvestigationRepository,
    QueueRepository,
    tenant_transaction,
)
from luma.persistence.models import QueueJobRow
from luma.workers import InvestigationWorker, primary_metric
from luma.workspace import Principal, Role, WorkspaceService

pytestmark = pytest.mark.integration

VIEWER_A = "viewer-a-" + "v" * 40
RESPONDER_A = "responder-a-" + "r" * 40
RESPONDER_B = "responder-b-" + "b" * 40


def grants() -> TokenRegistry:
    return TokenRegistry(
        [
            TokenGrant(
                sha256=token_digest(VIEWER_A),
                tenant_id=TENANT_A,
                subject="ana@a",
                roles=frozenset({Role.VIEWER}),
            ),
            TokenGrant(
                sha256=token_digest(RESPONDER_A),
                tenant_id=TENANT_A,
                subject="rui@a",
                roles=frozenset({Role.RESPONDER}),
            ),
            TokenGrant(
                sha256=token_digest(RESPONDER_B),
                tenant_id=TENANT_B,
                subject="bia@b",
                roles=frozenset({Role.RESPONDER}),
            ),
        ]
    )


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def setup(
    database: tuple[Engine, sessionmaker[Session], str],
) -> tuple[TestClient, sessionmaker[Session], Resource, Any, Resource, Any]:
    _, factory, _ = database
    resource_a, inv_a = seed(factory, TENANT_A)
    resource_b, inv_b = seed(factory, TENANT_B)
    app = create_app(
        workspace_service=WorkspaceService(factory, clock=lambda: NOW + timedelta(seconds=5)),
        authenticator=grants(),
    )
    return TestClient(app), factory, resource_a, inv_a, resource_b, inv_b


def test_requests_without_valid_bearer_are_rejected(setup: Any) -> None:
    client, *_ = setup
    for headers in ({}, {"Authorization": "Basic abc"}, auth("x" * 40), auth("short")):
        response = client.get("/v1/investigations", headers=headers)
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"


def test_unconfigured_workspace_fails_closed() -> None:
    client = TestClient(create_app())
    assert client.get("/v1/investigations", headers=auth(VIEWER_A)).status_code == 503
    configured = TestClient(create_app(authenticator=grants()))
    assert configured.get("/v1/investigations", headers=auth(VIEWER_A)).status_code == 503


def test_lists_only_own_tenant(setup: Any) -> None:
    client, _, _, inv_a, _, inv_b = setup
    listed = client.get("/v1/investigations", headers=auth(VIEWER_A)).json()
    assert [item["investigation_id"] for item in listed] == [str(inv_a.investigation_id)]
    assert listed[0]["resource_name"] == "web-01"
    other = client.get("/v1/investigations", headers=auth(RESPONDER_B)).json()
    assert [item["investigation_id"] for item in other] == [str(inv_b.investigation_id)]
    filtered = client.get("/v1/investigations?state=completed", headers=auth(VIEWER_A)).json()
    assert filtered == []
    assert client.get("/v1/investigations?limit=0", headers=auth(VIEWER_A)).status_code == 422


def test_other_tenant_ids_look_missing(setup: Any) -> None:
    client, _, _, inv_a, _, _ = setup
    path = f"/v1/investigations/{inv_a.investigation_id}"
    for suffix in ("", "/timeline", "/evidence"):
        assert client.get(path + suffix, headers=auth(RESPONDER_B)).status_code == 404
    assert client.post(path + "/cancel", headers=auth(RESPONDER_B)).status_code == 404
    feedback = {"verdict": "incorrect"}
    assert (
        client.post(path + "/feedback", json=feedback, headers=auth(RESPONDER_B)).status_code == 404
    )
    assert client.get(f"/v1/investigations/{uuid4()}", headers=auth(VIEWER_A)).status_code == 404


def test_viewer_cannot_act(setup: Any) -> None:
    client, _, resource_a, inv_a, _, _ = setup
    path = f"/v1/investigations/{inv_a.investigation_id}"
    assert client.get(path, headers=auth(VIEWER_A)).status_code == 200
    assert client.post(path + "/cancel", headers=auth(VIEWER_A)).status_code == 403
    assert (
        client.post(
            path + "/feedback", json={"verdict": "confirmed"}, headers=auth(VIEWER_A)
        ).status_code
        == 403
    )
    created = client.post(
        "/v1/investigations",
        json={"resource_id": str(resource_a.resource_id)},
        headers=auth(VIEWER_A),
    )
    assert created.status_code == 403


def test_responder_creates_manual_investigation_and_job(setup: Any) -> None:
    client, factory, resource_a, _, resource_b, _ = setup
    response = client.post(
        "/v1/investigations",
        json={"resource_id": str(resource_a.resource_id), "incident_id": "INC-42"},
        headers=auth(RESPONDER_A),
    )
    assert response.status_code == 202
    body = response.json()
    assert body["state"] == "received"
    assert body["incident_id"] == "INC-42"
    new_id = UUID(body["investigation_id"])
    with tenant_transaction(factory, TENANT_A) as session:
        jobs = session.scalar(
            select(func.count())
            .select_from(QueueJobRow)
            .where(QueueJobRow.investigation_id == new_id)
        )
        stored = InvestigationRepository(session, TENANT_A).get(new_id)
    assert jobs == 1
    assert stored is not None and stored.tenant_id == TENANT_A

    timeline = client.get(f"/v1/investigations/{new_id}/timeline", headers=auth(VIEWER_A)).json()
    assert [(e["kind"], e["title"], e["actor"]) for e in timeline] == [
        ("state", "received", "system")
    ]

    foreign = client.post(
        "/v1/investigations",
        json={"resource_id": str(resource_b.resource_id)},
        headers=auth(RESPONDER_A),
    )
    assert foreign.status_code == 404
    smuggled = client.post(
        "/v1/investigations",
        json={"resource_id": str(resource_a.resource_id), "tenant_id": str(TENANT_B)},
        headers=auth(RESPONDER_A),
    )
    assert smuggled.status_code == 422


def test_cancel_once_and_feedback_only_when_finished(setup: Any) -> None:
    client, _, _, inv_a, _, _ = setup
    path = f"/v1/investigations/{inv_a.investigation_id}"
    early = client.post(
        path + "/feedback", json={"verdict": "confirmed"}, headers=auth(RESPONDER_A)
    )
    assert early.status_code == 409

    detail = client.get(path, headers=auth(VIEWER_A)).json()
    assert detail["can_cancel"] is True and detail["can_give_feedback"] is False

    cancelled = client.post(path + "/cancel", headers=auth(RESPONDER_A))
    assert cancelled.status_code == 200
    assert cancelled.json()["state"] == "cancelled"
    assert client.post(path + "/cancel", headers=auth(RESPONDER_A)).status_code == 409

    detail = client.get(path, headers=auth(VIEWER_A)).json()
    assert detail["summary"]["state"] == "cancelled"
    assert detail["can_cancel"] is False and detail["can_give_feedback"] is True

    feedback = client.post(
        path + "/feedback",
        json={
            "verdict": "false_positive",
            "outcome": "resolved",
            "actual_cause": "deploy ruim; password=hunter2 vazou no log",
            "action_taken": "rollback",
        },
        headers=auth(RESPONDER_A),
    )
    assert feedback.status_code == 201
    saved = feedback.json()
    assert saved["author"] == "rui@a"
    assert "hunter2" not in saved["actual_cause"]

    for bad in (
        {"verdict": "maybe"},
        {"verdict": "confirmed", "author": "someone-else"},
        {"verdict": "confirmed", "actual_cause": "x" * 2_001},
    ):
        assert (
            client.post(path + "/feedback", json=bad, headers=auth(RESPONDER_A)).status_code == 422
        )

    timeline = client.get(path + "/timeline", headers=auth(VIEWER_A)).json()
    assert [(e["kind"], e["title"]) for e in timeline] == [
        ("state", "received"),
        ("state", "cancelled"),
        ("feedback", "false_positive / resolved"),
    ]
    assert timeline[1]["actor"] == "rui@a"
    detail = client.get(path, headers=auth(VIEWER_A)).json()
    assert [f["verdict"] for f in detail["feedback"]] == ["false_positive"]


def test_worker_runs_investigation_and_workspace_shows_result(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    _, factory, _ = database
    resource, inv = seed(factory, TENANT_A)
    event = Event(
        tenant_id=TENANT_A,
        event_id=uuid4(),
        source="zabbix",
        source_event_id="zbx-1",
        resource_id=resource.resource_id,
        severity=EventSeverity.HIGH,
        state=EventState.OPEN,
        title="CPU alta em web-01",
        occurred_at=NOW - timedelta(minutes=1),
        received_at=NOW,
        labels={"luma.metric": "cpu.util"},
    )
    with tenant_transaction(factory, TENANT_A) as session:
        EventRepository(session, TENANT_A).add(event)
        EventRepository(session, TENANT_A).link_investigation(event.event_id, inv.investigation_id)
        QueueRepository(session, TENANT_A).enqueue(inv.investigation_id, available_at=NOW)
    assert primary_metric(event) == "cpu.util"

    runner = investigator(factory, [plan(resource.resource_id), supported], resource)
    worker = InvestigationWorker(factory, runner, worker_id="w1", clock=lambda: NOW)
    outcomes = worker.drain([TENANT_A, TENANT_B])
    assert [(o.investigation_id, o.state, o.ran) for o in outcomes] == [
        (inv.investigation_id, InvestigationState.COMPLETED, True)
    ]
    assert worker.run_once(TENANT_A) is None

    service = WorkspaceService(factory, clock=lambda: NOW)
    viewer = Principal(tenant_id=TENANT_A, subject="ana@a", roles=frozenset({Role.VIEWER}))
    detail = service.detail(viewer, inv.investigation_id)
    assert detail.summary.state is InvestigationState.COMPLETED
    assert detail.rounds_used == 2
    assert detail.hypotheses[0].status == "supported"
    evidence = service.evidence(viewer, inv.investigation_id)
    assert evidence and all(e.summary for e in evidence)
    assert set(detail.hypotheses[0].supports) <= {e.evidence_id for e in evidence}
    kinds = [entry.kind.value for entry in service.timeline(viewer, inv.investigation_id)]
    assert kinds[0] == "event"
    assert "evidence" in kinds and kinds.count("state") >= 5
    other = Principal(tenant_id=TENANT_B, subject="x", roles=frozenset({Role.RESPONDER}))
    with pytest.raises(Exception, match="investigation"):
        service.detail(other, inv.investigation_id)


def test_worker_completes_terminal_jobs_and_fails_after_max_attempts(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    _, factory, _ = database
    _, finished = seed(factory, TENANT_A)
    _, flaky = seed(factory, TENANT_B)
    store = PostgresInvestigationStore(factory)
    assert store.request_cancel(TENANT_A, finished.investigation_id, NOW, actor="rui@a")
    with tenant_transaction(factory, TENANT_A) as session:
        QueueRepository(session, TENANT_A).enqueue(finished.investigation_id, available_at=NOW)
    with tenant_transaction(factory, TENANT_B) as session:
        QueueRepository(session, TENANT_B).enqueue(flaky.investigation_id, available_at=NOW)

    class Crashing:
        calls = 0

        def run(self, data: Any) -> Any:
            Crashing.calls += 1
            raise RuntimeError("boom")

    clock = {"now": NOW}
    worker = InvestigationWorker(
        factory,
        Crashing(),
        worker_id="w2",
        lease_for=timedelta(seconds=30),
        max_attempts=2,
        clock=lambda: clock["now"],
    )
    done = worker.run_once(TENANT_A)
    assert done is not None and done.ran is False
    assert done.state is InvestigationState.CANCELLED
    assert Crashing.calls == 0

    for _ in range(2):
        with pytest.raises(RuntimeError):
            worker.run_once(TENANT_B)
        assert worker.run_once(TENANT_B) is None  # leased, not yet expired
        clock["now"] += timedelta(seconds=31)
    final = worker.run_once(TENANT_B)
    assert final is not None and final.state is InvestigationState.FAILED
    assert Crashing.calls == 2
    with tenant_transaction(factory, TENANT_B) as session:
        assert (
            InvestigationRepository(session, TENANT_B).state_of(flaky.investigation_id)
            is InvestigationState.FAILED
        )
        actors = [
            a
            for _, a, _ in InvestigationRepository(session, TENANT_B).transitions(
                flaky.investigation_id
            )
        ]
    assert actors == ["system", "worker"]
    with pytest.raises(ValueError):
        InvestigationWorker(factory, Crashing(), worker_id="")

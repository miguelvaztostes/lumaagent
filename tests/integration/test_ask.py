"""Ask Luma: answers only from the investigation's own evidence, read-only, tenant-scoped."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_investigator_postgres import NOW, TENANT_A, TENANT_B, investigator, plan, seed, supported
from test_workspace import RESPONDER_B, VIEWER_A, auth, grants

from luma.api.app import create_app
from luma.models import GuardedModelClient, InMemoryTraceSink
from luma.models.contracts import ModelRequest, ModelUnavailable
from luma.models.fake import FakeModelClient
from luma.persistence import QueueRepository, tenant_transaction
from luma.workers import InvestigationWorker
from luma.workspace import NotFound, Principal, Role, WorkspaceService
from luma.workspace.ask import AskService, AskUnavailable

pytestmark = pytest.mark.integration

VIEWER = Principal(tenant_id=TENANT_A, subject="ana@a", roles=frozenset({Role.VIEWER}))


def finished(database: tuple[Engine, sessionmaker[Session], str]) -> tuple[Any, Any]:
    _, factory, _ = database
    resource, inv = seed(factory, TENANT_A)
    seed(factory, TENANT_B)
    with tenant_transaction(factory, TENANT_A) as session:
        QueueRepository(session, TENANT_A).enqueue(inv.investigation_id, available_at=NOW)
    runner = investigator(factory, [plan(resource.resource_id), supported], resource)
    InvestigationWorker(factory, runner, worker_id="w1", clock=lambda: NOW).drain([TENANT_A])
    return factory, inv


def service(factory: Any, script: list[Any]) -> tuple[AskService, FakeModelClient]:
    fake = FakeModelClient(script)
    guarded = GuardedModelClient(fake, traces=InMemoryTraceSink(), backoff_seconds=0)
    workspace = WorkspaceService(factory, clock=lambda: NOW + timedelta(seconds=5))
    return AskService(workspace, guarded), fake


def test_answer_keeps_only_citations_from_this_investigation(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    factory, inv = finished(database)
    workspace = WorkspaceService(factory, clock=lambda: NOW)
    evidence = workspace.evidence(VIEWER, inv.investigation_id)
    real = evidence[0].evidence_id

    def reply(request: ModelRequest) -> str:
        return json.dumps(
            {
                "answer": "A CPU subiu.",
                "cited_evidence": [str(real), str(uuid4())],
                "inconclusive": False,
            }
        )

    ask, fake = service(factory, [reply])
    answer = ask.ask(VIEWER, inv.investigation_id, "Por que a CPU subiu?")
    assert answer.cited_evidence == (real,)
    assert answer.inconclusive is False
    sent = fake.requests[0]
    assert sent.messages[0].text == "Por que a CPU subiu?"
    sources = {block.source for block in sent.messages[0].untrusted}
    assert f"evidence:{real}" in sources and "investigation" in sources
    assert "somente leitura" in sent.instructions


def test_answer_without_valid_citation_is_inconclusive(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    factory, inv = finished(database)
    ask, _ = service(
        factory,
        [
            json.dumps(
                {"answer": "Foi o disco.", "cited_evidence": [str(uuid4())], "inconclusive": False}
            )
        ],
    )
    answer = ask.ask(VIEWER, inv.investigation_id, "Foi o disco?")
    assert answer.cited_evidence == () and answer.inconclusive is True


def test_model_failure_and_other_tenant_fail_closed(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    factory, inv = finished(database)
    ask, _ = service(factory, [ModelUnavailable("x"), ModelUnavailable("x")])
    with pytest.raises(AskUnavailable):
        ask.ask(VIEWER, inv.investigation_id, "O que houve?")
    other = Principal(tenant_id=TENANT_B, subject="bia@b", roles=frozenset({Role.VIEWER}))
    ask, fake = service(factory, [])
    with pytest.raises(NotFound):
        ask.ask(other, inv.investigation_id, "O que houve?")
    assert fake.requests == []


def test_ask_endpoint(database: tuple[Engine, sessionmaker[Session], str]) -> None:
    factory, inv = finished(database)
    workspace = WorkspaceService(factory, clock=lambda: NOW)
    plain = TestClient(create_app(workspace_service=workspace, authenticator=grants()))
    path = f"/v1/investigations/{inv.investigation_id}/ask"
    assert plain.post(path, json={"question": "ok?"}, headers=auth(VIEWER_A)).status_code == 503

    ask, _ = service(
        factory, [json.dumps({"answer": "Sem dados.", "cited_evidence": [], "inconclusive": True})]
    )
    client = TestClient(
        create_app(workspace_service=workspace, authenticator=grants(), ask_service=ask)
    )
    response = client.post(path, json={"question": "O que houve?"}, headers=auth(VIEWER_A))
    assert response.status_code == 200
    assert response.json()["inconclusive"] is True
    assert client.post(path, json={"question": "x"}, headers=auth(VIEWER_A)).status_code == 422
    assert client.post(path, json={"question": "O que houve?"}).status_code == 401
    other = client.post(path, json={"question": "O que houve?"}, headers=auth(RESPONDER_B))
    assert other.status_code == 404

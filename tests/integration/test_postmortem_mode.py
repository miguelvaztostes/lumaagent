"""T24: finished investigation -> blameless postmortem and status-update drafts."""

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_investigator_postgres import NOW, TENANT_A, TENANT_B, investigator, plan, seed, supported
from test_workspace import RESPONDER_A, RESPONDER_B, VIEWER_A, auth, grants

from luma.api.app import create_app
from luma.domain import Event, EventSeverity, EventState
from luma.modes import InvalidArtifact, Mode, ModesService
from luma.persistence import EventRepository, QueueRepository, tenant_transaction
from luma.postmortem import PostmortemService
from luma.workers import InvestigationWorker
from luma.workspace import Principal, Role, WorkspaceService
from luma.workspace.service import FeedbackInput, Outcome, Verdict

pytestmark = pytest.mark.integration

RUI = Principal(tenant_id=TENANT_A, subject="rui@a", roles=frozenset({Role.RESPONDER}))
BIA = Principal(tenant_id=TENANT_B, subject="bia@b", roles=frozenset({Role.RESPONDER}))


def test_postmortem_from_finished_investigation(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    _, factory, _ = database
    resource, inv = seed(factory, TENANT_A)
    seed(factory, TENANT_B)
    event = Event(
        tenant_id=TENANT_A,
        event_id=uuid4(),
        source="zabbix",
        source_event_id="zbx-pm",
        resource_id=resource.resource_id,
        severity=EventSeverity.HIGH,
        state=EventState.OPEN,
        title="CPU alta em web-01 <script>x</script> [link](http://evil)",
        occurred_at=NOW - timedelta(minutes=1),
        received_at=NOW,
        labels={"luma.metric": "cpu.util"},
    )
    with tenant_transaction(factory, TENANT_A) as session:
        EventRepository(session, TENANT_A).add(event)
        EventRepository(session, TENANT_A).link_investigation(event.event_id, inv.investigation_id)
        QueueRepository(session, TENANT_A).enqueue(inv.investigation_id, available_at=NOW)

    workspace = WorkspaceService(factory, clock=lambda: NOW + timedelta(minutes=20))
    modes = ModesService(factory, clock=lambda: NOW)
    service = PostmortemService(modes, workspace)
    session_id = modes.create_session(RUI, Mode.POSTMORTEM, "Pos incidente").session_id

    with pytest.raises(InvalidArtifact, match="still running"):
        service.generate(RUI, session_id, inv.investigation_id)

    runner = investigator(factory, [plan(resource.resource_id), supported], resource)
    InvestigationWorker(factory, runner, worker_id="w1", clock=lambda: NOW).drain([TENANT_A])

    first = service.generate(RUI, session_id, inv.investigation_id)
    text = modes.version(RUI, first[0].artifact_id).content or ""
    assert "INCONCLUSIVO" in text and "rui@a" not in text
    assert "<script>" not in text and "[link](" not in text
    assert r"\[link\](http" in text

    workspace.give_feedback(
        RUI,
        inv.investigation_id,
        FeedbackInput(
            verdict=Verdict.CONFIRMED,
            outcome=Outcome.RESOLVED,
            actual_cause="Job de backup concorrente saturou a CPU",
            action_taken="Backup movido para a madrugada",
        ),
    )
    drafts = service.generate(RUI, session_id, inv.investigation_id)
    assert [d.name for d in drafts] == ["postmortem.md", "status-updates.md"]
    assert all(d.author == "luma:postmortem" and d.version == 2 for d in drafts)
    postmortem = modes.version(RUI, drafts[0].artifact_id).content or ""
    assert "Job de backup concorrente" in postmortem and "INCONCLUSIVO" not in postmortem
    assert "rui@a" not in postmortem and "(responder)" in postmortem
    updates = modes.version(RUI, drafts[1].artifact_id).content or ""
    assert "## 3. Resolvido" in updates and "nunca envia" in updates

    with pytest.raises(Exception, match="investigation"):
        service.generate(BIA, session_id, inv.investigation_id)

    client = TestClient(
        create_app(workspace_service=workspace, modes_service=modes, authenticator=grants())
    )
    url = f"/v1/sessions/{session_id}/postmortem"
    body = {"investigation_id": str(inv.investigation_id)}
    assert client.post(url, json=body).status_code == 401
    assert client.post(url, json=body, headers=auth(VIEWER_A)).status_code == 403
    assert client.post(url, json=body, headers=auth(RESPONDER_B)).status_code == 404
    created = client.post(url, json=body, headers=auth(RESPONDER_A))
    assert created.status_code == 201
    assert {item["name"] for item in created.json()} == {"postmortem.md", "status-updates.md"}

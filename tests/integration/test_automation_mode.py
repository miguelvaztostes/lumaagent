"""T26: toil inventory from recorded alerts and feedback; runbook and playbook drafts."""

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_investigator_postgres import NOW, TENANT_A, TENANT_B, seed
from test_workspace import RESPONDER_A, VIEWER_A, auth, grants

from luma.api.app import create_app
from luma.automation import AutomationService
from luma.domain import Event, EventSeverity, EventState, Investigation
from luma.modes import Mode, ModesService
from luma.persistence import EventRepository, InvestigationRepository, tenant_transaction
from luma.persistence.models import InvestigationFeedbackRow
from luma.workspace import Forbidden, Principal, Role

pytestmark = pytest.mark.integration

RUI = Principal(tenant_id=TENANT_A, subject="rui@a", roles=frozenset({Role.RESPONDER}))
ANA = Principal(tenant_id=TENANT_A, subject="ana@a", roles=frozenset({Role.VIEWER}))


def test_toil_inventory_and_procedure(database: tuple[Engine, sessionmaker[Session], str]) -> None:
    _, factory, _ = database
    resource, base = seed(factory, TENANT_A)
    other, _ = seed(factory, TENANT_B)
    with tenant_transaction(factory, TENANT_A) as db:
        for i in range(3):
            inv = base.model_copy(update={"investigation_id": uuid4()})
            InvestigationRepository(db, TENANT_A).add(Investigation.model_validate(inv))
            event = Event(
                tenant_id=TENANT_A,
                event_id=uuid4(),
                source="zabbix",
                source_event_id=f"z-{i}",
                resource_id=resource.resource_id,
                severity=EventSeverity.HIGH,
                state=EventState.OPEN,
                title=f"nginx sem resposta em 10.0.0.{i} token=abc123secretvalue{i}",
                occurred_at=NOW - timedelta(days=i),
                received_at=NOW - timedelta(days=i),
            )
            repo = EventRepository(db, TENANT_A)
            repo.add(event)
            repo.link_investigation(event.event_id, inv.investigation_id)
            if i < 2:
                db.add(
                    InvestigationFeedbackRow(
                        feedback_id=uuid4(),
                        tenant_id=TENANT_A,
                        investigation_id=inv.investigation_id,
                        author="rui@a",
                        verdict="confirmed",
                        outcome="resolved",
                        actual_cause=None,
                        action_taken="Reiniciei o nginx",
                        created_at=NOW,
                    )
                )
        EventRepository(db, TENANT_A).add(
            Event(
                tenant_id=TENANT_A,
                event_id=uuid4(),
                source="zabbix",
                source_event_id="old",
                resource_id=resource.resource_id,
                severity=EventSeverity.HIGH,
                state=EventState.OPEN,
                title="alerta antigo",
                occurred_at=NOW - timedelta(days=60),
                received_at=NOW - timedelta(days=60),
            )
        )
    with tenant_transaction(factory, TENANT_B) as db:
        EventRepository(db, TENANT_B).add(
            Event(
                tenant_id=TENANT_B,
                event_id=uuid4(),
                source="zabbix",
                source_event_id="b",
                resource_id=other.resource_id,
                severity=EventSeverity.HIGH,
                state=EventState.OPEN,
                title="segredo do cliente B",
                occurred_at=NOW,
                received_at=NOW,
            )
        )

    modes = ModesService(factory, clock=lambda: NOW)
    service = AutomationService(factory, modes, clock=lambda: NOW + timedelta(hours=1))
    session_id = modes.create_session(RUI, Mode.AUTOMATION, "Toil").session_id
    with pytest.raises(Forbidden):
        service.inventory(ANA, session_id)
    (draft,) = service.inventory(RUI, session_id, days=30)
    text = modes.version(RUI, draft.artifact_id).content or ""
    assert "reiniciei o nginx (2x)" in text and "| 3 |" in text
    assert "cliente B" not in text and "alerta antigo" not in text
    assert "abc123secretvalue" not in text

    client = TestClient(create_app(modes_service=modes, authenticator=grants()))
    url = f"/v1/sessions/{session_id}/automation/procedure"
    body = {
        "title": "Reiniciar nginx travado",
        "trigger": "nginx sem resposta",
        "steps": [
            {"kind": "restart_service", "service": "nginx"},
            {"kind": "check_http", "port": 80},
        ],
    }
    assert client.post(url, json=body, headers=auth(VIEWER_A)).status_code == 403
    bad = {**body, "steps": [{"kind": "restart_service", "service": "nginx"}]}
    assert client.post(url, json=bad, headers=auth(RESPONDER_A)).status_code == 422
    created = client.post(url, json=body, headers=auth(RESPONDER_A))
    assert created.status_code == 201
    assert [i["name"] for i in created.json()] == [
        "automation/reiniciar-nginx-travado/runbook.md",
        "automation/reiniciar-nginx-travado/playbook.yml",
    ]
    toil = client.post(
        f"/v1/sessions/{session_id}/automation/toil", json={"days": 7}, headers=auth(RESPONDER_A)
    )
    assert toil.status_code == 201

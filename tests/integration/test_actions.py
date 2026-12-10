"""T28: action controller with four eyes, plan hash, expiry, shadow, lock and audit."""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, update
from sqlalchemy.orm import Session, sessionmaker
from test_investigator_postgres import NOW, TENANT_A, TENANT_B, seed
from test_workspace import RESPONDER_A, RESPONDER_B, VIEWER_A, auth

from luma.actions import ActionService, PlanState, SimulatedExecutor
from luma.api.app import create_app
from luma.api.auth import TokenGrant, TokenRegistry, token_digest
from luma.modes import InvalidArtifact
from luma.persistence import tenant_transaction
from luma.persistence.models import ActionPlanRow
from luma.workspace import Conflict, Forbidden, NotFound, Principal, Role

pytestmark = pytest.mark.integration

RUI = Principal(tenant_id=TENANT_A, subject="rui@a", roles=frozenset({Role.RESPONDER}))
LIA = Principal(tenant_id=TENANT_A, subject="lia@a", roles=frozenset({Role.RESPONDER}))
ANA = Principal(tenant_id=TENANT_A, subject="ana@a", roles=frozenset({Role.VIEWER}))
BIA = Principal(tenant_id=TENANT_B, subject="bia@b", roles=frozenset({Role.RESPONDER}))
SECOND_A = "responder-a2-" + "s" * 40


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> Any:
        return self.now


def build(
    database: tuple[Engine, sessionmaker[Session], str], *, shadow: bool = False, **fail: Any
) -> tuple[ActionService, Clock, UUID, sessionmaker[Session]]:
    _, factory, _ = database
    resource, _ = seed(factory, TENANT_A)
    seed(factory, TENANT_B)
    clock = Clock()
    service = ActionService(
        factory, SimulatedExecutor(**fail), is_shadow=lambda _t: shadow, clock=clock
    )
    return service, clock, resource.resource_id, factory


def restart(service: ActionService, resource: UUID, who: Principal = RUI) -> Any:
    return service.propose(
        who,
        resource_id=resource,
        action="restart_service",
        params={"service": "nginx"},
        reason="nginx travado, mesmo sintoma do runbook",
    )


def test_full_flow_with_four_eyes_and_audit(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    service, clock, resource, _ = build(database)
    plan = restart(service, resource)
    assert plan.state is PlanState.PROPOSED and plan.dry_run["changes_system"] is False
    assert plan.risk == "medium" and plan.executor == "simulated"

    with pytest.raises(Forbidden):
        service.approve(ANA, plan.plan_id, plan.plan_hash)
    with pytest.raises(Forbidden, match="four eyes"):
        service.approve(RUI, plan.plan_id, plan.plan_hash)
    with pytest.raises(Conflict, match="hash"):
        service.approve(LIA, plan.plan_id, "0" * 64)
    with pytest.raises(NotFound):
        service.approve(BIA, plan.plan_id, plan.plan_hash)
    with pytest.raises(Conflict, match="only approved"):
        service.execute(RUI, plan.plan_id, plan.plan_hash)

    approved = service.approve(LIA, plan.plan_id, plan.plan_hash)
    assert approved.state is PlanState.APPROVED and approved.approved_by == "lia@a"
    with pytest.raises(Conflict, match="hash"):
        service.execute(RUI, plan.plan_id, "f" * 64)
    clock.now += timedelta(minutes=5)
    done = service.execute(RUI, plan.plan_id, plan.plan_hash)
    assert done.state is PlanState.SUCCEEDED and done.result and done.result["verify"]["ok"]
    assert [e.kind for e in done.events] == ["proposed", "approved", "executing", "succeeded"]
    with pytest.raises(Conflict):
        service.execute(RUI, plan.plan_id, plan.plan_hash)
    assert [p.plan_id for p in service.list(ANA)] == [plan.plan_id]
    assert service.list(BIA) == []


def test_invalid_proposals(database: tuple[Engine, sessionmaker[Session], str]) -> None:
    service, _, resource, _ = build(database)
    with pytest.raises(NotFound):
        service.propose(
            RUI, resource_id=resource, action="run_shell", params={}, reason="porque sim"
        )
    with pytest.raises(InvalidArtifact):
        service.propose(
            RUI,
            resource_id=resource,
            action="restart_service",
            params={"service": "a;b"},
            reason="motivo",
        )
    with pytest.raises(InvalidArtifact):
        service.propose(
            RUI,
            resource_id=resource,
            action="restart_service",
            params={"service": "a"},
            reason="   ",
        )
    with pytest.raises(NotFound):
        restart(service, resource, BIA)  # resource of another tenant looks missing
    with pytest.raises(NotFound):
        restart(service, uuid4())
    with pytest.raises(Forbidden):
        restart(service, resource, ANA)


def test_expiry_rejection_and_cancel(database: tuple[Engine, sessionmaker[Session], str]) -> None:
    service, clock, resource, _ = build(database)
    stale = restart(service, resource)
    clock.now += timedelta(minutes=31)
    assert service.get(ANA, stale.plan_id).state is PlanState.EXPIRED
    with pytest.raises(Conflict):
        service.approve(LIA, stale.plan_id, stale.plan_hash)

    late = restart(service, resource)
    service.approve(LIA, late.plan_id, late.plan_hash)
    clock.now += timedelta(minutes=16)
    with pytest.raises(Conflict, match="expired"):
        service.execute(RUI, late.plan_id, late.plan_hash)
    assert service.get(ANA, late.plan_id).state is PlanState.EXPIRED

    rejected = service.reject(LIA, restart(service, resource).plan_id, "usar escala em vez disso")
    assert rejected.state is PlanState.REJECTED and rejected.events[-1].detail.startswith("usar")
    cancelled = service.cancel(RUI, restart(service, resource).plan_id)
    assert cancelled.state is PlanState.CANCELLED
    with pytest.raises(Conflict):
        service.cancel(RUI, cancelled.plan_id)


def test_shadow_blocks_execution(database: tuple[Engine, sessionmaker[Session], str]) -> None:
    service, _, resource, _ = build(database, shadow=True)
    plan = restart(service, resource)
    service.approve(LIA, plan.plan_id, plan.plan_hash)
    with pytest.raises(Conflict, match="shadow"):
        service.execute(RUI, plan.plan_id, plan.plan_hash)
    after = service.get(ANA, plan.plan_id)
    assert after.state is PlanState.APPROVED and after.events[-1].kind == "blocked"


def test_lock_and_failures(database: tuple[Engine, sessionmaker[Session], str]) -> None:
    service, _, resource, factory = build(
        database, fail_execute={"rollback_deployment"}, fail_verify={"scale_deployment"}
    )
    first, second = restart(service, resource), restart(service, resource)
    for plan in (first, second):
        service.approve(LIA, plan.plan_id, plan.plan_hash)
    with tenant_transaction(factory, TENANT_A) as db:  # simulate a run in progress
        db.execute(
            update(ActionPlanRow)
            .where(ActionPlanRow.plan_id == first.plan_id)
            .values(state="executing")
        )
    with pytest.raises(Conflict, match="another action"):
        service.execute(RUI, second.plan_id, second.plan_hash)
    assert service.get(ANA, second.plan_id).state is PlanState.APPROVED

    def run(action: str, params: dict[str, Any]) -> Any:
        plan = service.propose(
            RUI, resource_id=resource, action=action, params=params, reason="teste de falha"
        )
        service.approve(LIA, plan.plan_id, plan.plan_hash)
        return plan

    with tenant_transaction(factory, TENANT_A) as db:
        db.execute(
            update(ActionPlanRow)
            .where(ActionPlanRow.plan_id == first.plan_id)
            .values(state="failed")
        )
    broken = run("rollback_deployment", {"namespace": "loja", "deployment": "api"})
    result = service.execute(RUI, broken.plan_id, broken.plan_hash)
    assert result.state is PlanState.FAILED and result.result == {"error": "RuntimeError"}
    scaled = run("scale_deployment", {"namespace": "loja", "deployment": "api", "replicas": 3})
    result = service.execute(RUI, scaled.plan_id, scaled.plan_hash)
    assert result.state is PlanState.VERIFY_FAILED and "desfazer" in result.events[-1].detail


def test_actions_api(database: tuple[Engine, sessionmaker[Session], str]) -> None:
    service, _, resource, _ = build(database)
    registry = TokenRegistry(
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
                sha256=token_digest(SECOND_A),
                tenant_id=TENANT_A,
                subject="lia@a",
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
    client = TestClient(create_app(action_service=service, authenticator=registry))
    assert client.get("/v1/actions/catalog").status_code == 401
    catalog = client.get("/v1/actions/catalog", headers=auth(VIEWER_A)).json()
    assert {item["action"] for item in catalog} >= {"restart_service", "rollback_deployment"}
    body = {
        "resource_id": str(resource),
        "action": "toggle_feature_flag",
        "params": {"flag": "checkout_v2", "enabled": False},
        "reason": "desligar fluxo novo de checkout",
    }
    assert client.post("/v1/actions", json=body, headers=auth(VIEWER_A)).status_code == 403
    created = client.post("/v1/actions", json=body, headers=auth(RESPONDER_A))
    assert created.status_code == 201
    plan = created.json()
    url = f"/v1/actions/{plan['plan_id']}"
    digest = {"plan_hash": plan["plan_hash"]}
    assert client.get(url, headers=auth(RESPONDER_B)).status_code == 404
    same = client.post(f"{url}/approve", json=digest, headers=auth(RESPONDER_A))
    assert same.status_code == 403
    assert (
        client.post(f"{url}/approve", json={"plan_hash": "x"}, headers=auth(SECOND_A)).status_code
        == 422
    )
    assert client.post(f"{url}/approve", json=digest, headers=auth(SECOND_A)).status_code == 200
    ran = client.post(f"{url}/execute", json=digest, headers=auth(RESPONDER_A))
    assert ran.status_code == 200 and ran.json()["state"] == "succeeded"
    again = client.post(f"{url}/execute", json=digest, headers=auth(RESPONDER_A))
    assert again.status_code == 409 and "succeeded" in again.json()["detail"]
    assert len(client.get("/v1/actions", headers=auth(VIEWER_A)).json()) == 1
    unknown = client.post(
        "/v1/actions", json={**body, "action": "reboot"}, headers=auth(RESPONDER_A)
    )
    assert unknown.status_code == 404
    other = client.post(f"/v1/actions/{uuid4()}/cancel", headers=auth(RESPONDER_A))
    assert other.status_code == 404
    reject = client.post("/v1/actions", json=body, headers=auth(RESPONDER_A)).json()
    rejected = client.post(
        f"/v1/actions/{reject['plan_id']}/reject", json={"note": "nao"}, headers=auth(SECOND_A)
    )
    assert rejected.json()["state"] == "rejected"
    assert (
        client.post(
            f"/v1/actions/{reject['plan_id']}/cancel", headers=auth(RESPONDER_A)
        ).status_code
        == 409
    )


def test_actions_unconfigured_fail_closed() -> None:
    client = TestClient(create_app(authenticator=TokenRegistry([])))
    assert client.get("/v1/actions", headers=auth(RESPONDER_A)).status_code in (401, 503)

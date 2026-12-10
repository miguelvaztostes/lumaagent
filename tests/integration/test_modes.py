"""T20: modes core on PostgreSQL with RLS: sessions, versioned artifacts, review, trail."""

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker
from test_investigator_postgres import NOW, TENANT_A, TENANT_B, seed

from luma.api.app import create_app
from luma.api.auth import TokenRegistry, grant_for
from luma.domain import Criticality
from luma.knowledge import TopologyService
from luma.modes import (
    ArtifactKind,
    DraftInput,
    InvalidArtifact,
    Mode,
    ModesService,
    Stage,
    StageStatus,
    VersionStatus,
)
from luma.persistence import tenant_transaction
from luma.workspace import Conflict, Forbidden, NotFound, Principal, Role

pytestmark = pytest.mark.integration

ANA = Principal(tenant_id=TENANT_A, subject="ana@a", roles=frozenset({Role.RESPONDER}))
RUI = Principal(tenant_id=TENANT_A, subject="rui@a", roles=frozenset({Role.RESPONDER}))
VIEWER = Principal(tenant_id=TENANT_A, subject="leo@a", roles=frozenset({Role.VIEWER}))
OTHER = Principal(tenant_id=TENANT_B, subject="eve@b", roles=frozenset({Role.RESPONDER}))

RULES = """groups:
  - name: checkout
    rules:
      - alert: CheckoutErrors
        expr: sum(rate(http_requests_total{job="checkout",code=~"5.."}[5m])) > 1
"""


@pytest.fixture
def setup(database: tuple[Engine, sessionmaker[Session], str]) -> tuple[ModesService, UUID]:
    _, factory, _ = database
    seed(factory, TENANT_A)
    seed(factory, TENANT_B)
    service = TopologyService(factory, clock=lambda: NOW).add_service(
        TENANT_A, "checkout", Criticality.CRITICAL, owner="pagamentos"
    )
    return ModesService(factory, clock=lambda: NOW), service.service_id


def draft(content: str = RULES, **overrides: Any) -> DraftInput:
    values: dict[str, Any] = {
        "kind": ArtifactKind.PROMETHEUS_RULES,
        "name": "alerts/checkout.rules.yaml",
        "content": content,
        "sources": ["repo:checkout/app.py:42"],
        "gaps": ["sem metrica de latencia"],
    }
    values.update(overrides)
    return DraftInput.model_validate(values, strict=False)


def test_versions_review_and_trail(setup: tuple[ModesService, UUID]) -> None:
    modes, service_id = setup
    session = modes.create_session(ANA, Mode.SLO, "SLO do checkout", service_id)
    v1 = modes.add_draft(ANA, session.session_id, draft())
    v2 = modes.add_draft(ANA, session.session_id, draft(RULES + "\n# ajuste\n"))
    assert (v1.version, v2.version) == (1, 2) and v1.artifact_id == v2.artifact_id
    assert v1.sha256 != v2.sha256
    [latest] = modes.artifacts(VIEWER, session.session_id)
    assert latest.version == 2 and latest.content is None
    assert modes.version(VIEWER, v1.artifact_id, 1).content == RULES

    with pytest.raises(Forbidden):
        modes.review(ANA, v2.artifact_id, 2, approve=True)  # four eyes
    with pytest.raises(Forbidden):
        modes.review(VIEWER, v2.artifact_id, 2, approve=True)
    approved = modes.review(RUI, v2.artifact_id, 2, approve=True, note="ok")
    assert approved.status is VersionStatus.APPROVED and approved.reviewed_by == "rui@a"
    with pytest.raises(Conflict):
        modes.review(RUI, v2.artifact_id, 2, approve=False)

    with pytest.raises(InvalidArtifact):  # done needs approved evidence
        modes.set_stage(ANA, service_id, Stage.SLO, StageStatus.DONE)
    with pytest.raises(InvalidArtifact):  # not_applicable needs a reason
        modes.set_stage(ANA, service_id, Stage.INVENTORY, StageStatus.NOT_APPLICABLE)
    trail = modes.set_stage(ANA, service_id, Stage.SLO, StageStatus.DONE, evidence=[v2.artifact_id])
    assert trail.done == 1 and trail.next_stage is Stage.INVENTORY
    trail = modes.set_stage(
        ANA, service_id, Stage.INVENTORY, StageStatus.NOT_APPLICABLE, note="servico unico"
    )
    assert trail.done == 2 and trail.next_stage is Stage.JOURNEYS
    assert [s.order for s in trail.stages] == list(range(1, 11))

    modes.close_session(ANA, session.session_id)
    with pytest.raises(Conflict):
        modes.add_draft(ANA, session.session_id, draft())
    with pytest.raises(Conflict):
        modes.close_session(ANA, session.session_id)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"content": "password: hunter2hunter2\n"}, "literal secret"),
        ({"content": "groups: [\n"}, "not valid"),
        ({"kind": ArtifactKind.TERRAFORM, "name": "main.tf"}, "does not produce"),
        ({"content": "   "}, "empty"),
        ({"content": "a: " + "x" * 270_000}, "256 KiB"),
    ],
)
def test_invalid_drafts_are_refused(
    setup: tuple[ModesService, UUID], overrides: dict[str, Any], message: str
) -> None:
    modes, service_id = setup
    session = modes.create_session(ANA, Mode.SLO, "x", service_id)
    with pytest.raises(InvalidArtifact, match=message):
        modes.add_draft(ANA, session.session_id, draft(**overrides))
    assert modes.artifacts(ANA, session.session_id) == []


def test_unsafe_names_are_rejected_by_schema() -> None:
    for name in ("../etc/passwd", "/abs.yaml", "Upper.yaml", "a//b.yaml", "a/../b"):
        with pytest.raises(ValueError):
            draft(name=name)


def test_other_tenant_sees_nothing(setup: tuple[ModesService, UUID]) -> None:
    modes, service_id = setup
    session = modes.create_session(ANA, Mode.SLO, "x", service_id)
    version = modes.add_draft(ANA, session.session_id, draft())
    modes.review(RUI, version.artifact_id, 1, approve=True)
    assert modes.list_sessions(OTHER) == []
    for call in (
        lambda: modes.artifacts(OTHER, session.session_id),
        lambda: modes.version(OTHER, version.artifact_id),
        lambda: modes.trail(OTHER, service_id),
        lambda: modes.create_session(OTHER, Mode.SLO, "x", service_id),
        lambda: modes.add_draft(OTHER, session.session_id, draft()),
    ):
        with pytest.raises(NotFound):
            call()
    other_service = TopologyService(modes._factory, clock=lambda: NOW).add_service(
        TENANT_B, "billing", Criticality.HIGH
    )
    with pytest.raises(InvalidArtifact):  # tenant A's approved artifact is not B's evidence
        modes.set_stage(
            OTHER,
            other_service.service_id,
            Stage.SLO,
            StageStatus.DONE,
            evidence=[version.artifact_id],
        )


def test_database_enforces_four_eyes_even_without_the_service(
    database: tuple[Engine, sessionmaker[Session], str], setup: tuple[ModesService, UUID]
) -> None:
    _, factory, _ = database
    modes, service_id = setup
    session = modes.create_session(ANA, Mode.SLO, "x", service_id)
    version = modes.add_draft(ANA, session.session_id, draft())
    with pytest.raises(DBAPIError), tenant_transaction(factory, TENANT_A) as db:
        db.execute(
            text(
                "UPDATE artifact_versions SET status='approved', reviewed_by=author, "
                "reviewed_at=now() WHERE artifact_id=:a"
            ),
            {"a": version.artifact_id},
        )


def test_api_flow_with_download(setup: tuple[ModesService, UUID]) -> None:
    modes, service_id = setup
    ana, rui = "a" * 40, "r" * 40
    registry = TokenRegistry(
        [
            grant_for(ana, TENANT_A, "ana@a", {Role.RESPONDER}),
            grant_for(rui, TENANT_A, "rui@a", {Role.RESPONDER}),
        ]
    )

    async def flow() -> None:
        app = create_app(authenticator=registry, modes_service=modes)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            a = {"Authorization": f"Bearer {ana}"}
            r = {"Authorization": f"Bearer {rui}"}
            assert (await client.get("/v1/modes")).status_code == 401
            catalog = (await client.get("/v1/modes", headers=a)).json()
            assert len(catalog["modes"]) == 10 and len(catalog["trail"]) == 10
            created = await client.post(
                "/v1/sessions",
                headers=a,
                json={"mode": "slo", "title": "SLO", "service_id": str(service_id)},
            )
            assert created.status_code == 201
            sid = created.json()["session_id"]
            bad = await client.post(
                f"/v1/sessions/{sid}/artifacts",
                headers=a,
                json={"kind": "slo_spec", "name": "slo.yaml", "content": "token: abcdefgh1234"},
            )
            assert bad.status_code == 422 and "abcdefgh1234" not in bad.text
            added = await client.post(
                f"/v1/sessions/{sid}/artifacts",
                headers=a,
                json={"kind": "slo_spec", "name": "slo/checkout.yaml", "content": "slo: 99.9\n"},
            )
            assert added.status_code == 201
            art = added.json()["artifact_id"]
            assert (
                await client.post(
                    f"/v1/artifacts/{art}/versions/1/review", headers=a, json={"approve": True}
                )
            ).status_code == 403
            assert (
                await client.post(
                    f"/v1/artifacts/{art}/versions/1/review", headers=r, json={"approve": True}
                )
            ).status_code == 200
            file = await client.get(f"/v1/artifacts/{art}/download", headers=a)
            assert file.text == "slo: 99.9\n"
            assert file.headers["x-luma-artifact-status"] == "approved"
            assert 'filename="checkout.yaml"' in file.headers["content-disposition"]
            done = await client.put(
                f"/v1/services/{service_id}/trail/slo",
                headers=a,
                json={"status": "done", "evidence": [art]},
            )
            assert done.status_code == 200 and done.json()["done"] == 1
            missing = await client.get(f"/v1/services/{uuid4()}/trail", headers=a)
            assert missing.status_code == 404

    asyncio.run(flow())

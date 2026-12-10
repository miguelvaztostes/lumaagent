"""T23: approved journey map -> SLO drafts; backtest endpoint."""

import asyncio
from datetime import timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_discovery import ANA, OTHER, SNAPSHOT, build
from test_investigator_postgres import NOW

from luma.api.app import create_app
from luma.api.auth import TokenRegistry, grant_for
from luma.modes import InvalidArtifact, Mode
from luma.slo import SloService
from luma.workspace import Conflict, NotFound, Principal, Role

pytestmark = pytest.mark.integration

RUI = Principal(tenant_id=ANA.tenant_id, subject="rui@a", roles=frozenset({Role.RESPONDER}))


def test_slo_mode_flow(database: tuple[Engine, sessionmaker[Session], str]) -> None:
    discovery, modes = build(database, None)
    found = discovery.run(
        ANA, modes.create_session(ANA, Mode.DISCOVERY, "Mapa").session_id, SNAPSHOT
    )
    slo = SloService(modes)
    session = modes.create_session(ANA, Mode.SLO, "SLOs da loja")
    with pytest.raises(Conflict):
        slo.generate(ANA, session.session_id, found.journey_map.artifact_id)
    modes.review(RUI, found.journey_map.artifact_id, 1, approve=True)
    with pytest.raises(NotFound):
        slo.generate(OTHER, session.session_id, found.journey_map.artifact_id)
    with pytest.raises(InvalidArtifact):
        modes.review(RUI, found.service_map.artifact_id, 1, approve=True)
        slo.generate(ANA, session.session_id, found.service_map.artifact_id)
    drafts = slo.generate(ANA, session.session_id, found.journey_map.artifact_id)
    assert sorted(d.name for d in drafts) == [
        "slo/burn-rate.rules.yaml",
        "slo/error-budget-policy.yaml",
        "slo/recording.rules.yaml",
        "slo/slos.yaml",
    ]
    assert all(d.author == "luma:slo" for d in drafts)


def test_backtest_api() -> None:
    token = "s" * 40
    registry = TokenRegistry([grant_for(token, ANA.tenant_id, "ana@a", {Role.VIEWER})])
    samples = [
        {
            "at": (NOW + timedelta(minutes=m)).isoformat(),
            "good": 50 if 60 <= m < 90 else 100,
            "total": 100,
        }
        for m in range(240)
    ]

    async def flow() -> None:
        app = create_app(authenticator=registry)
        headers = {"Authorization": f"Bearer {token}"}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            assert (await client.post("/v1/slo/backtest", json={})).status_code == 401
            bad = await client.post(
                "/v1/slo/backtest",
                headers=headers,
                json={"target": 0.999, "samples": [{"at": NOW.isoformat(), "good": 5, "total": 3}]},
            )
            assert bad.status_code == 422
            ok = await client.post(
                "/v1/slo/backtest", headers=headers, json={"target": 0.999, "samples": samples}
            )
            assert ok.status_code == 200
            body = ok.json()
            assert body["first_page"] is not None and body["budget_remaining"] < 0
            assert {f["severity"] for f in body["firings"]} >= {"page"}

    asyncio.run(flow())

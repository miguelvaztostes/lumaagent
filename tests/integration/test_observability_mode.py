"""T22: discovery -> human approval -> observability drafts, scoped per tenant."""

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_discovery import ANA, OTHER, SNAPSHOT, build

from luma.api.app import create_app
from luma.api.auth import TokenRegistry, grant_for
from luma.modes import ArtifactKind, InvalidArtifact, Mode, VersionStatus
from luma.observability import ObservabilityService
from luma.workspace import Conflict, NotFound, Principal, Role

pytestmark = pytest.mark.integration

RUI = Principal(tenant_id=ANA.tenant_id, subject="rui@a", roles=frozenset({Role.RESPONDER}))


def test_observability_needs_an_approved_map_and_drafts_everything(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    discovery, modes = build(database, None)
    found = discovery.run(
        ANA, modes.create_session(ANA, Mode.DISCOVERY, "Mapa").session_id, SNAPSHOT
    )
    observability = ObservabilityService(modes)
    session = modes.create_session(ANA, Mode.OBSERVABILITY, "Instrumentar a loja")

    with pytest.raises(Conflict):
        observability.generate(ANA, session.session_id, found.service_map.artifact_id)
    with pytest.raises(InvalidArtifact):
        observability.generate(ANA, session.session_id, found.journey_map.artifact_id)
    modes.review(RUI, found.service_map.artifact_id, 1, approve=True)
    with pytest.raises(NotFound):
        observability.generate(OTHER, session.session_id, found.service_map.artifact_id)

    drafts = observability.generate(ANA, session.session_id, found.service_map.artifact_id)
    kinds = sorted(d.kind.value for d in drafts)
    assert kinds == [
        "grafana_dashboard",
        "instrumentation_plan",
        "otel_collector_config",
        "prometheus_rules",
    ]
    assert all(d.status is VersionStatus.DRAFT and d.author == "luma:observability" for d in drafts)
    assert all(d.sources == (f"artifact:{found.service_map.artifact_id}@v1",) for d in drafts)
    again = observability.generate(ANA, session.session_id, found.service_map.artifact_id)
    assert {d.version for d in again} == {2}  # regenerating creates new versions

    with pytest.raises(InvalidArtifact):  # wrong mode for these kinds
        wrong = modes.create_session(ANA, Mode.POSTMORTEM, "x")
        observability.generate(ANA, wrong.session_id, found.service_map.artifact_id)
    assert modes.artifacts(ANA, wrong.session_id) == []


def test_observability_api(database: tuple[Engine, sessionmaker[Session], str]) -> None:
    discovery, modes = build(database, None)
    found = discovery.run(
        ANA, modes.create_session(ANA, Mode.DISCOVERY, "Mapa").session_id, SNAPSHOT
    )
    modes.review(RUI, found.service_map.artifact_id, 1, approve=True)
    token = "o" * 40
    registry = TokenRegistry([grant_for(token, ANA.tenant_id, "ana@a", {Role.RESPONDER})])

    async def flow() -> None:
        app = create_app(authenticator=registry, modes_service=modes, discovery_service=discovery)
        headers = {"Authorization": f"Bearer {token}"}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            sid = (
                await client.post(
                    "/v1/sessions", headers=headers, json={"mode": "observability", "title": "x"}
                )
            ).json()["session_id"]
            bad = await client.post(
                f"/v1/sessions/{sid}/observability",
                headers=headers,
                json={
                    "service_map_artifact_id": str(found.service_map.artifact_id),
                    "error_ratio": 2,
                },
            )
            assert bad.status_code == 422
            ok = await client.post(
                f"/v1/sessions/{sid}/observability",
                headers=headers,
                json={"service_map_artifact_id": str(found.service_map.artifact_id)},
            )
            assert ok.status_code == 201
            assert ArtifactKind.PROMETHEUS_RULES.value in {a["kind"] for a in ok.json()}

    asyncio.run(flow())

"""T25: approved journey map (+ optional approved SLO spec) -> business KPI drafts."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_discovery import ANA, OTHER, SNAPSHOT, build

from luma.api.app import create_app
from luma.api.auth import TokenRegistry, grant_for
from luma.business import BusinessService
from luma.modes import ArtifactKind, InvalidArtifact, Mode
from luma.slo import SloService
from luma.workspace import Conflict, NotFound, Principal, Role

pytestmark = pytest.mark.integration

RUI = Principal(tenant_id=ANA.tenant_id, subject="rui@a", roles=frozenset({Role.RESPONDER}))


def test_business_mode_flow(database: tuple[Engine, sessionmaker[Session], str]) -> None:
    discovery, modes = build(database, None)
    found = discovery.run(
        ANA, modes.create_session(ANA, Mode.DISCOVERY, "Mapa").session_id, SNAPSHOT
    )
    business = BusinessService(modes)
    session = modes.create_session(ANA, Mode.BUSINESS_OBSERVABILITY, "KPIs")
    journeys = found.journey_map.artifact_id
    with pytest.raises(Conflict):
        business.generate(ANA, session.session_id, journeys)
    modes.review(RUI, journeys, 1, approve=True)
    with pytest.raises(NotFound):
        business.generate(OTHER, session.session_id, journeys)

    drafts = business.generate(ANA, session.session_id, journeys)
    assert [d.kind for d in drafts] == [ArtifactKind.BUSINESS_KPIS, ArtifactKind.GRAFANA_DASHBOARD]
    assert "Sem SLO aprovado: KPIs ainda nao ligados a SLOs" in drafts[0].gaps

    slo_session = modes.create_session(ANA, Mode.SLO, "SLOs")
    slos = next(
        d
        for d in SloService(modes).generate(ANA, slo_session.session_id, journeys)
        if d.kind is ArtifactKind.SLO_SPEC
    )
    with pytest.raises(Conflict):
        business.generate(ANA, session.session_id, journeys, slos.artifact_id)
    modes.review(RUI, slos.artifact_id, 1, approve=True)
    with pytest.raises(InvalidArtifact):
        business.generate(ANA, session.session_id, slos.artifact_id)
    linked = business.generate(ANA, session.session_id, journeys, slos.artifact_id)
    content = modes.version(ANA, linked[0].artifact_id).content or ""
    assert "-availability" in content and len(linked[0].sources) == 2

    token = "b" * 40
    client = TestClient(
        create_app(
            modes_service=modes,
            authenticator=TokenRegistry(
                [grant_for(token, ANA.tenant_id, "ana@a", {Role.RESPONDER})]
            ),
        )
    )
    response = client.post(
        f"/v1/sessions/{session.session_id}/business",
        headers={"Authorization": f"Bearer {token}"},
        json={"journey_map_artifact_id": str(journeys)},
    )
    assert response.status_code == 201
    assert [i["name"] for i in response.json()] == ["business/kpis.yaml", "business/dashboard.json"]

"""T27: CI/CD and IaC modes: reviews from a snapshot, pipeline from an approved service map."""

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_discovery import ANA, OTHER, SNAPSHOT, build

from luma.api.app import create_app
from luma.api.auth import TokenRegistry, grant_for
from luma.delivery import DeliveryService
from luma.modes import ArtifactKind, InvalidArtifact, Mode
from luma.workspace import Conflict, NotFound, Principal, Role

pytestmark = pytest.mark.integration

RUI = Principal(tenant_id=ANA.tenant_id, subject="rui@a", roles=frozenset({Role.RESPONDER}))
WORKFLOW = (
    "on: push\njobs:\n  deploy:\n    runs-on: ubuntu-latest\n"
    "    steps:\n      - uses: actions/checkout@v4\n"
)


def test_delivery_modes(database: tuple[Engine, sessionmaker[Session], str]) -> None:
    discovery, modes = build(database, None)
    found = discovery.run(
        ANA, modes.create_session(ANA, Mode.DISCOVERY, "Mapa").session_id, SNAPSHOT
    )
    delivery = DeliveryService(modes)
    cicd = modes.create_session(ANA, Mode.CICD, "Pipeline").session_id
    iac = modes.create_session(ANA, Mode.IAC, "Infra").session_id
    service_map = found.service_map.artifact_id

    with pytest.raises(Conflict):
        delivery.propose_pipeline(ANA, cicd, service_map)
    modes.review(RUI, service_map, 1, approve=True)
    with pytest.raises(NotFound):
        delivery.propose_pipeline(OTHER, cicd, service_map)
    with pytest.raises(InvalidArtifact):
        delivery.propose_pipeline(ANA, iac, service_map)  # IaC sessions cannot hold pipelines
    (pipeline,) = delivery.propose_pipeline(ANA, cicd, service_map)
    assert pipeline.kind is ArtifactKind.PIPELINE and pipeline.author == "luma:delivery"
    jobs = yaml.safe_load(modes.version(ANA, pipeline.artifact_id).content or "")["jobs"]
    assert "deploy-production-canary" in jobs

    (baseline,) = delivery.terraform_baseline(ANA, iac)
    assert baseline.kind is ArtifactKind.TERRAFORM

    token = "d" * 40
    client = TestClient(
        create_app(
            modes_service=modes,
            authenticator=TokenRegistry(
                [grant_for(token, ANA.tenant_id, "ana@a", {Role.RESPONDER})]
            ),
        )
    )
    headers = {"Authorization": f"Bearer {token}"}
    snapshot = {
        "name": "loja",
        "files": [
            {"path": ".github/workflows/ci.yml", "content": WORKFLOW},
            {"path": "infra/main.tf", "content": 'resource "x" "y" {\n  acl = "public-read"\n}\n'},
            {"path": ".env", "content": "TOKEN=ignored"},
        ],
    }
    review = client.post(f"/v1/sessions/{cicd}/cicd/review", headers=headers, json=snapshot)
    assert review.status_code == 201
    text = modes.version(ANA, review.json()[0]["artifact_id"]).content or ""
    assert "deploy-without-environment" in text and "no-tests" in text
    infra = client.post(f"/v1/sessions/{iac}/iac/review", headers=headers, json=snapshot)
    assert infra.status_code == 201
    text = modes.version(ANA, infra.json()[0]["artifact_id"]).content or ""
    assert "public-acl" in text and ".env" not in text
    bad = client.post(
        f"/v1/sessions/{iac}/iac/review",
        headers=headers,
        json={"name": "x", "files": [{"path": "../etc/passwd", "content": "x"}]},
    )
    assert bad.status_code == 422
    assert client.post(f"/v1/sessions/{iac}/iac/baseline", headers=headers).status_code == 201
    azure = client.post(
        f"/v1/sessions/{iac}/iac/baseline", headers=headers, json={"cloud": "azure"}
    )
    assert azure.status_code == 201
    assert azure.json()[0]["name"] == "iac/terraform/baseline-azure.tf"
    bad = client.post(f"/v1/sessions/{iac}/iac/baseline", headers=headers, json={"cloud": "ibm"})
    assert bad.status_code == 422
    assert (
        client.post(
            f"/v1/sessions/{cicd}/cicd/pipeline",
            headers=headers,
            json={"service_map_artifact_id": str(service_map)},
        ).status_code
        == 201
    )

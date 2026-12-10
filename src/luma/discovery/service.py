"""Discovery mode: scan a snapshot, optionally let the model group routes into journeys, and
store the result as draft artifacts for human review.

The model only sees scanner facts as untrusted data and may only cite fact ids that exist; any
step citing an unknown or non-route fact is dropped. Nothing is written to the topology until a
person approves the service map.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from luma.discovery.scanner import DiscoveryReport, scan
from luma.discovery.snapshot import RepositorySnapshot
from luma.domain import Criticality
from luma.knowledge import TopologyService
from luma.models import GuardedModelClient, Message, ModelError, ModelRequest, UntrustedBlock
from luma.models.contracts import Role as MessageRole
from luma.modes import ArtifactKind, ArtifactVersion, DraftInput, InvalidArtifact, ModesService
from luma.modes.service import VersionStatus
from luma.persistence import tenant_transaction
from luma.persistence.models import TopologyServiceRow
from luma.workspace import Conflict, Forbidden, Principal, Role

AGENT = "luma:discovery"
TOKEN_BUDGET = 40_000
INSTRUCTIONS_ID = "discovery.journeys@v1"
INSTRUCTIONS = (
    "Voce agrupa rotas HTTP ja descobertas em jornadas criticas de usuario (login, cadastro, "
    "compra, busca...). Use somente os ids de fatos fornecidos nos blocos de dados. Nao invente "
    "rotas, servicos nem jornadas sem rota. Se nao houver base, devolva lista vazia e explique a "
    "lacuna. Responda em portugues."
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ProposedStep(_Strict):
    fact_id: Annotated[str, Field(pattern=r"^f[0-9]{1,6}$")]
    purpose: Annotated[str, Field(min_length=1, max_length=200)]


class ProposedJourney(_Strict):
    name: Annotated[str, Field(min_length=1, max_length=80)]
    description: Annotated[str, Field(min_length=1, max_length=400)]
    steps: Annotated[list[ProposedStep], Field(min_length=1, max_length=20)]


class JourneyProposal(_Strict):
    journeys: Annotated[list[ProposedJourney], Field(max_length=10)]
    gaps: Annotated[list[Annotated[str, Field(max_length=300)]], Field(max_length=20)]


@dataclass(frozen=True)
class DiscoveryResult:
    service_map: ArtifactVersion
    journey_map: ArtifactVersion
    gaps: tuple[str, ...]
    model_used: bool


def _facts_blocks(report: DiscoveryReport) -> tuple[UntrustedBlock, ...]:
    routes = [
        {"id": f.fact_id, "route": f.value, "source": f.source, "scope": f.scope}
        for f in report.facts
        if f.kind == "route"
    ][:400]
    services = [
        {"name": s["name"], "kind": s["kind"], "root": s["root"], "frameworks": s["frameworks"]}
        for s in report.service_map()["services"]
    ]
    return (
        UntrustedBlock(source="discovery:services", content=json.dumps(services)[:32_000]),
        UntrustedBlock(source="discovery:routes", content=json.dumps(routes)[:32_000]),
    )


def validated_journeys(proposal: JourneyProposal, report: DiscoveryReport) -> list[dict[str, Any]]:
    routes = {f.fact_id: f for f in report.facts if f.kind == "route"}
    owner = {fact_id: s.name for s in report.services.values() for fact_id in s.routes}
    journeys = []
    for journey in proposal.journeys:
        steps = [step for step in journey.steps if step.fact_id in routes]
        if not steps:
            continue  # nothing to point at: drop instead of trusting the model
        journeys.append(
            {
                "name": journey.name,
                "status": "candidate",
                "basis": "proposta do modelo sobre rotas descobertas; confirme com o time",
                "description": journey.description,
                "steps": [
                    {
                        "route": routes[s.fact_id].value,
                        "purpose": s.purpose,
                        "service": owner.get(s.fact_id),
                        "fact": s.fact_id,
                        "source": routes[s.fact_id].source,
                    }
                    for s in steps
                ],
            }
        )
    return journeys


class DiscoveryService:
    def __init__(
        self,
        factory: sessionmaker[Session],
        modes: ModesService,
        *,
        model: GuardedModelClient | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._factory = factory
        self._modes = modes
        self._model = model
        self._clock = clock

    def run(
        self, principal: Principal, session_id: UUID, snapshot: RepositorySnapshot
    ) -> DiscoveryResult:
        report = scan(snapshot)
        journeys = report.journeys
        gaps = list(report.gaps)
        model_used = False
        if self._model is not None and any(f.kind == "route" for f in report.facts):
            try:
                result = self._model.complete(
                    ModelRequest(
                        tenant_id=principal.tenant_id,
                        investigation_id=session_id,
                        instructions_id=INSTRUCTIONS_ID,
                        instructions=INSTRUCTIONS,
                        messages=(
                            Message(
                                role=MessageRole.USER,
                                text="Agrupe as rotas em jornadas criticas.",
                                untrusted=_facts_blocks(report),
                            ),
                        ),
                        max_output_tokens=4_000,
                    ),
                    JourneyProposal,
                    token_budget=TOKEN_BUDGET,
                )
                proposed = validated_journeys(result.output, report)
                if proposed:
                    journeys = proposed
                    model_used = True
                gaps.extend(f"modelo: {gap}" for gap in result.output.gaps)
            except ModelError:
                gaps.append("modelo indisponivel; jornadas inferidas so por regra")
        sources = tuple(f.source for f in report.facts[:50])
        service_map = self._modes.add_draft(
            principal,
            session_id,
            DraftInput(
                kind=ArtifactKind.SERVICE_MAP,
                name="discovery/service-map.json",
                content=json.dumps(report.service_map(), indent=2, ensure_ascii=False),
                sources=sources,
                gaps=tuple(g[:400] for g in gaps[:50]),
            ),
            author=AGENT,
        )
        journey_doc = report.journey_map() | {"journeys": journeys, "gaps": gaps}
        journey_map = self._modes.add_draft(
            principal,
            session_id,
            DraftInput(
                kind=ArtifactKind.JOURNEY_MAP,
                name="discovery/journey-map.json",
                content=json.dumps(journey_doc, indent=2, ensure_ascii=False),
                sources=sources,
                gaps=tuple(g[:400] for g in gaps[:50]),
            ),
            author=AGENT,
        )
        return DiscoveryResult(service_map, journey_map, tuple(gaps), model_used)

    def import_services(self, principal: Principal, artifact_id: UUID) -> list[str]:
        """Create topology services from an *approved* service map. Idempotent by name."""
        if not principal.has(Role.RESPONDER):
            raise Forbidden("responder role required")
        version = self._modes.version(principal, artifact_id)
        if version.kind is not ArtifactKind.SERVICE_MAP:
            raise InvalidArtifact("artifact is not a service map")
        if version.status is not VersionStatus.APPROVED:
            raise Conflict("service map must be approved before import")
        data = json.loads(version.content or "{}")
        wanted = [
            str(item["name"])[:160]
            for item in data.get("services", [])
            if isinstance(item, dict) and item.get("kind") in {"app", "datastore", "queue"}
        ]
        with tenant_transaction(self._factory, principal.tenant_id) as db:
            existing = set(
                db.scalars(
                    select(TopologyServiceRow.name).where(
                        TopologyServiceRow.tenant_id == principal.tenant_id
                    )
                ).all()
            )
        topology = TopologyService(self._factory, clock=self._clock)
        created = []
        for name in sorted(set(wanted) - existing):
            topology.add_service(principal.tenant_id, name, Criticality.MEDIUM)
            created.append(name)
        return created

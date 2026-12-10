"""Business observability mode: approved journeys (and optionally SLOs) in, KPI drafts out."""

import json
from uuid import UUID

from luma.business.generator import generate
from luma.modes import ArtifactKind, ArtifactVersion, DraftInput, InvalidArtifact, ModesService
from luma.workspace import Principal

AGENT = "luma:business"


class BusinessService:
    def __init__(self, modes: ModesService) -> None:
        self._modes = modes

    def generate(
        self,
        principal: Principal,
        session_id: UUID,
        journey_map_id: UUID,
        slo_spec_id: UUID | None = None,
    ) -> list[ArtifactVersion]:
        source = self._modes.approved_input(principal, journey_map_id, ArtifactKind.JOURNEY_MAP)
        try:
            journey_map = json.loads(source.content or "")
        except ValueError:
            raise InvalidArtifact("journey map is not valid json") from None
        references = [f"artifact:{source.artifact_id}@v{source.version}"]
        slo_spec = None
        gaps = ["KPIs propostos: confirmar metas e donos com o negocio"]
        if slo_spec_id is not None:
            slo = self._modes.approved_input(principal, slo_spec_id, ArtifactKind.SLO_SPEC)
            slo_spec = slo.content
            references.append(f"artifact:{slo.artifact_id}@v{slo.version}")
        else:
            gaps.append("Sem SLO aprovado: KPIs ainda nao ligados a SLOs")
        files = generate(journey_map, slo_spec)
        if not files:
            raise InvalidArtifact("journey map has no journey with routes; map journeys first")
        drafts = [
            DraftInput(
                kind=ArtifactKind(item.kind),
                name=item.name,
                content=item.content,
                sources=tuple(references),
                gaps=tuple(gaps),
            )
            for item in files
        ]
        return self._modes.add_drafts(principal, session_id, drafts, author=AGENT)

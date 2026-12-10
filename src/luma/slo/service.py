"""SLO mode: approved journey map in, reviewable SLO artifacts out."""

import json
from uuid import UUID

from luma.modes import ArtifactKind, ArtifactVersion, DraftInput, InvalidArtifact, ModesService
from luma.slo.generator import SloTargets, generate
from luma.workspace import Principal

AGENT = "luma:slo"


class SloService:
    def __init__(self, modes: ModesService) -> None:
        self._modes = modes

    def generate(
        self,
        principal: Principal,
        session_id: UUID,
        journey_map_id: UUID,
        targets: SloTargets | None = None,
    ) -> list[ArtifactVersion]:
        source = self._modes.approved_input(principal, journey_map_id, ArtifactKind.JOURNEY_MAP)
        try:
            journey_map = json.loads(source.content or "")
        except ValueError:
            raise InvalidArtifact("journey map is not valid json") from None
        files = generate(journey_map, targets)
        if not files:
            raise InvalidArtifact("journey map has no journey with routes; map journeys first")
        reference = f"artifact:{source.artifact_id}@v{source.version}"
        drafts = [
            DraftInput(
                kind=ArtifactKind(item.kind),
                name=item.name,
                content=item.content,
                sources=(reference,),
                gaps=("SLO proposto: confirmar metas e donos com o time",),
            )
            for item in files
        ]
        return self._modes.add_drafts(principal, session_id, drafts, author=AGENT)

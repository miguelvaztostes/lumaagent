"""Observability mode: turn an approved service map into reviewable observability artifacts."""

import json
from uuid import UUID

from luma.modes import ArtifactKind, ArtifactVersion, DraftInput, InvalidArtifact, ModesService
from luma.observability.generator import Thresholds, generate
from luma.workspace import Principal

AGENT = "luma:observability"


class ObservabilityService:
    def __init__(self, modes: ModesService) -> None:
        self._modes = modes

    def generate(
        self,
        principal: Principal,
        session_id: UUID,
        service_map_id: UUID,
        thresholds: Thresholds | None = None,
    ) -> list[ArtifactVersion]:
        source = self._modes.approved_input(principal, service_map_id, ArtifactKind.SERVICE_MAP)
        try:
            service_map = json.loads(source.content or "")
        except ValueError:
            raise InvalidArtifact("service map is not valid json") from None
        reference = f"artifact:{source.artifact_id}@v{source.version}"
        gaps = tuple(str(g)[:400] for g in service_map.get("gaps", [])[:50])
        drafts = [
            DraftInput(
                kind=ArtifactKind(item.kind),
                name=item.name,
                content=item.content,
                sources=(reference,),
                gaps=gaps,
            )
            for item in generate(service_map, thresholds)
        ]
        return self._modes.add_drafts(principal, session_id, drafts, author=AGENT)

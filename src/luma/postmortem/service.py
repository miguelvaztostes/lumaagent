"""Postmortem mode: a finished investigation in, reviewable drafts out."""

from uuid import UUID

from luma.investigation.states import TERMINAL
from luma.modes import ArtifactKind, ArtifactVersion, DraftInput, InvalidArtifact, ModesService
from luma.postmortem.generator import IncidentRecord, generate
from luma.workspace import Principal
from luma.workspace.service import WorkspaceService

AGENT = "luma:postmortem"


class PostmortemService:
    def __init__(self, modes: ModesService, workspace: WorkspaceService) -> None:
        self._modes = modes
        self._workspace = workspace

    def generate(
        self, principal: Principal, session_id: UUID, investigation_id: UUID
    ) -> list[ArtifactVersion]:
        detail = self._workspace.detail(principal, investigation_id)
        if detail.summary.state not in TERMINAL:
            raise InvalidArtifact("investigation is still running; wait until it finishes")
        record = IncidentRecord(
            detail=detail,
            timeline=tuple(self._workspace.timeline(principal, investigation_id)),
            evidence=tuple(self._workspace.evidence(principal, investigation_id)),
        )
        reference = f"investigation:{investigation_id}"
        drafts = [
            DraftInput(
                kind=ArtifactKind(item.kind),
                name=item.name,
                content=item.content,
                sources=(reference,),
                gaps=item.gaps,
            )
            for item in generate(record)
        ]
        return self._modes.add_drafts(principal, session_id, drafts, author=AGENT)

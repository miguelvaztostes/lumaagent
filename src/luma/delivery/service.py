"""CI/CD and infrastructure-as-code modes: rule-based reviews and proposed baselines."""

import json
from uuid import UUID

from luma.delivery import iac_review, pipeline_review
from luma.delivery.findings import report
from luma.delivery.pipeline import generate
from luma.delivery.terraform import Cloud, baseline, gaps
from luma.discovery.snapshot import RepositorySnapshot
from luma.modes import ArtifactKind, ArtifactVersion, DraftInput, InvalidArtifact, ModesService
from luma.workspace import Principal

AGENT = "luma:delivery"


class DeliveryService:
    def __init__(self, modes: ModesService) -> None:
        self._modes = modes

    def _store(
        self, principal: Principal, session_id: UUID, draft: DraftInput
    ) -> list[ArtifactVersion]:
        return self._modes.add_drafts(principal, session_id, [draft], author=AGENT)

    def review_pipelines(
        self, principal: Principal, session_id: UUID, snapshot: RepositorySnapshot
    ) -> list[ArtifactVersion]:
        files, findings = pipeline_review.review(snapshot.usable_files())
        content = report("Revisao de CI/CD", f"pipelines de `{snapshot.name}`", files, findings)
        gaps = () if files else ("Nenhum pipeline encontrado no snapshot",)
        return self._store(
            principal,
            session_id,
            DraftInput(
                kind=ArtifactKind.PIPELINE_REVIEW,
                name="cicd/pipeline-review.md",
                content=content,
                sources=(f"snapshot:{snapshot.name}",),
                gaps=gaps,
            ),
        )

    def propose_pipeline(
        self, principal: Principal, session_id: UUID, service_map_id: UUID
    ) -> list[ArtifactVersion]:
        source = self._modes.approved_input(principal, service_map_id, ArtifactKind.SERVICE_MAP)
        try:
            service_map = json.loads(source.content or "")
        except ValueError:
            raise InvalidArtifact("service map is not valid json") from None
        content, gaps = generate(service_map)
        if not content:
            raise InvalidArtifact("service map has no service with code in this repository")
        return self._store(
            principal,
            session_id,
            DraftInput(
                kind=ArtifactKind.PIPELINE,
                name="cicd/github-actions-delivery.yml",
                content=content,
                sources=(f"artifact:{source.artifact_id}@v{source.version}",),
                gaps=gaps,
            ),
        )

    def review_iac(
        self, principal: Principal, session_id: UUID, snapshot: RepositorySnapshot
    ) -> list[ArtifactVersion]:
        files, findings = iac_review.review(snapshot.usable_files())
        content = report(
            "Revisao de infraestrutura como codigo",
            f"Terraform e Ansible de `{snapshot.name}`",
            files,
            findings,
        )
        gaps = () if files else ("Nenhum arquivo Terraform ou Ansible encontrado no snapshot",)
        return self._store(
            principal,
            session_id,
            DraftInput(
                kind=ArtifactKind.IAC_REVIEW,
                name="iac/review.md",
                content=content,
                sources=(f"snapshot:{snapshot.name}",),
                gaps=gaps,
            ),
        )

    def terraform_baseline(
        self, principal: Principal, session_id: UUID, cloud: Cloud = Cloud.CUSTOM
    ) -> list[ArtifactVersion]:
        return self._store(
            principal,
            session_id,
            DraftInput(
                kind=ArtifactKind.TERRAFORM,
                name=f"iac/terraform/baseline-{cloud.value}.tf",
                content=baseline(cloud),
                sources=("luma:baseline",),
                gaps=gaps(cloud),
            ),
        )

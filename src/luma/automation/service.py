"""Automation mode: toil inventory from recorded alerts, then runbook and playbook drafts."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from luma.automation.procedure import Procedure, playbook, runbook
from luma.automation.toil import AlertGroup, inventory, signature
from luma.evidence.redaction import redact
from luma.modes import ArtifactKind, ArtifactVersion, DraftInput, ModesService
from luma.persistence import tenant_transaction
from luma.persistence.models import EventRow, InvestigationFeedbackRow, ResourceRow
from luma.slo.generator import _slug as slug
from luma.workspace import Forbidden, Principal, Role

AGENT = "luma:automation"
MAX_EVENTS = 20_000


class AutomationService:
    def __init__(
        self,
        factory: sessionmaker[Session],
        modes: ModesService,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._factory = factory
        self._modes = modes
        self._clock = clock

    def _groups(self, tenant: UUID, since: datetime) -> list[AlertGroup]:
        with tenant_transaction(self._factory, tenant) as db:
            names = dict(
                db.execute(
                    select(ResourceRow.resource_id, ResourceRow.name).where(
                        ResourceRow.tenant_id == tenant
                    )
                ).all()
            )
            events = db.execute(
                select(
                    EventRow.title,
                    EventRow.resource_id,
                    EventRow.received_at,
                    EventRow.investigation_id,
                )
                .where(EventRow.tenant_id == tenant, EventRow.received_at >= since)
                .order_by(EventRow.received_at.desc())
                .limit(MAX_EVENTS)
            ).all()
            actions: dict[UUID, list[str]] = {}
            for feedback_investigation, action in db.execute(
                select(
                    InvestigationFeedbackRow.investigation_id,
                    InvestigationFeedbackRow.action_taken,
                ).where(
                    InvestigationFeedbackRow.tenant_id == tenant,
                    InvestigationFeedbackRow.created_at >= since,
                    InvestigationFeedbackRow.action_taken.is_not(None),
                )
            ).all():
                if action:
                    actions.setdefault(feedback_investigation, []).append(redact(action).text[:300])
        groups: dict[str, AlertGroup] = {}
        seen: set[UUID] = set()
        for title, resource_id, at, investigation_id in events:
            clean = redact(title).text
            key = signature(clean)
            group = groups.setdefault(key, AlertGroup(key, clean))
            group.add(names.get(resource_id, str(resource_id)), at, str(investigation_id or ""))
            if investigation_id and investigation_id not in seen:
                seen.add(investigation_id)
                group.actions += actions.get(investigation_id, [])
        return list(groups.values())

    def inventory(
        self, principal: Principal, session_id: UUID, days: int = 30
    ) -> list[ArtifactVersion]:
        if not principal.has(Role.RESPONDER):
            raise Forbidden("responder role required")
        now = self._clock()
        groups = self._groups(principal.tenant_id, now - timedelta(days=days))
        content, gaps = inventory(groups, days, now)
        draft = DraftInput(
            kind=ArtifactKind.TOIL_INVENTORY,
            name="automation/toil-inventory.md",
            content=content,
            sources=(f"events:last-{days}d", "investigation_feedback"),
            gaps=gaps,
        )
        return self._modes.add_drafts(principal, session_id, [draft], author=AGENT)

    def procedure(
        self, principal: Principal, session_id: UUID, procedure: Procedure
    ) -> list[ArtifactVersion]:
        base = f"automation/{slug(procedure.title)}"
        gaps = ("Testar com --check --diff em um host de homologacao antes de usar",)
        drafts = [
            DraftInput(
                kind=ArtifactKind.RUNBOOK,
                name=f"{base}/runbook.md",
                content=runbook(procedure),
                sources=("procedure:input",),
                gaps=gaps,
            ),
            DraftInput(
                kind=ArtifactKind.ANSIBLE_PLAYBOOK,
                name=f"{base}/playbook.yml",
                content=playbook(procedure),
                sources=("procedure:input",),
                gaps=gaps,
            ),
        ]
        return self._modes.add_drafts(principal, session_id, drafts, author=AGENT)

"""Action controller: propose, approve (four eyes), execute once, verify, audit.

Separation from investigation: the investigator never calls this service. A person (or a
model suggestion a person submits) proposes a plan from the closed catalog; another person
approves that exact plan hash; execution needs a fresh approval, a tenant outside shadow
mode and the resource lock. Every step is recorded in ``action_events``.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from luma.actions.catalog import ACTIONS, UnknownAction, plan_hash, validate
from luma.actions.executor import Executor, PlanSpec
from luma.domain.base import AwareDateTime, DomainModel
from luma.modes import InvalidArtifact
from luma.persistence import tenant_transaction
from luma.persistence.models import ActionEventRow, ActionPlanRow, ResourceRow
from luma.workspace import Conflict, Forbidden, NotFound, Principal, Role

PROPOSAL_TTL = timedelta(minutes=30)
APPROVAL_TTL = timedelta(minutes=15)
MAX_LIST = 100


class PlanState(StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    EXECUTING = "executing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    VERIFY_FAILED = "verify_failed"


OPEN = (PlanState.PROPOSED, PlanState.APPROVED)


class ActionEvent(DomainModel):
    kind: str
    actor: str
    detail: str
    at: AwareDateTime


class ActionPlan(DomainModel):
    plan_id: UUID
    resource_id: UUID
    investigation_id: UUID | None
    action: str
    title: str
    params: dict[str, Any]
    reason: str
    risk: str
    undo: str
    plan_hash: str
    state: PlanState
    executor: str
    dry_run: dict[str, Any]
    result: dict[str, Any] | None
    proposed_by: str
    approved_by: str | None
    created_at: AwareDateTime
    expires_at: AwareDateTime
    events: tuple[ActionEvent, ...] = ()


class ActionService:
    def __init__(
        self,
        factory: sessionmaker[Session],
        executor: Executor,
        *,
        is_shadow: Callable[[UUID], bool] = lambda _tenant: True,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._factory = factory
        self._executor = executor
        self._is_shadow = is_shadow
        self._clock = clock

    # -- helpers ------------------------------------------------------------------------------

    @staticmethod
    def _require(principal: Principal, role: Role) -> None:
        if not principal.has(role):
            raise Forbidden(f"{role.value} role required")

    def _event(self, db: Session, row: ActionPlanRow, kind: str, actor: str, detail: str) -> None:
        db.add(
            ActionEventRow(
                event_id=uuid4(),
                tenant_id=row.tenant_id,
                plan_id=row.plan_id,
                kind=kind,
                actor=actor,
                detail=detail[:400],
                at=self._clock(),
            )
        )

    def _row(
        self, db: Session, tenant: UUID, plan_id: UUID, *, lock: bool = False
    ) -> ActionPlanRow:
        query = select(ActionPlanRow).where(
            ActionPlanRow.tenant_id == tenant, ActionPlanRow.plan_id == plan_id
        )
        row = db.scalars(query.with_for_update() if lock else query).one_or_none()
        if row is None:
            raise NotFound("action plan")
        return row

    def _expire_if_due(self, db: Session, row: ActionPlanRow) -> None:
        if row.state in OPEN and self._clock() >= row.expires_at:
            row.state = PlanState.EXPIRED.value
            self._event(db, row, "expired", "luma", "prazo de aprovacao ou execucao vencido")

    def _view(self, db: Session, row: ActionPlanRow, *, events: bool = True) -> ActionPlan:
        spec = ACTIONS[row.action]
        trail: tuple[ActionEvent, ...] = ()
        if events:
            trail = tuple(
                ActionEvent(kind=e.kind, actor=e.actor, detail=e.detail, at=e.at)
                for e in db.scalars(
                    select(ActionEventRow)
                    .where(
                        ActionEventRow.tenant_id == row.tenant_id,
                        ActionEventRow.plan_id == row.plan_id,
                    )
                    .order_by(ActionEventRow.at, ActionEventRow.seq)
                ).all()
            )
        return ActionPlan(
            plan_id=row.plan_id,
            resource_id=row.resource_id,
            investigation_id=row.investigation_id,
            action=row.action,
            title=spec.title,
            params=dict(row.params),
            reason=row.reason,
            risk=row.risk,
            undo=spec.undo,
            plan_hash=row.plan_hash,
            state=PlanState(row.state),
            executor=row.executor,
            dry_run=dict(row.dry_run),
            result=dict(row.result) if row.result is not None else None,
            proposed_by=row.proposed_by,
            approved_by=row.approved_by,
            created_at=row.created_at,
            expires_at=row.expires_at,
            events=trail,
        )

    @staticmethod
    def _spec(db: Session, row: ActionPlanRow) -> PlanSpec:
        resource = db.get(ResourceRow, row.resource_id)
        return PlanSpec(
            plan_id=row.plan_id,
            tenant_id=row.tenant_id,
            resource_name=resource.name if resource else str(row.resource_id),
            environment=resource.environment if resource else "unknown",
            action=row.action,
            params=dict(row.params),
        )

    # -- reads --------------------------------------------------------------------------------

    def get(self, principal: Principal, plan_id: UUID) -> ActionPlan:
        self._require(principal, Role.VIEWER)
        with tenant_transaction(self._factory, principal.tenant_id) as db:
            row = self._row(db, principal.tenant_id, plan_id)
            self._expire_if_due(db, row)
            return self._view(db, row)

    def list(self, principal: Principal, limit: int = 50) -> list[ActionPlan]:
        self._require(principal, Role.VIEWER)
        tenant = principal.tenant_id
        with tenant_transaction(self._factory, tenant) as db:
            rows = db.scalars(
                select(ActionPlanRow)
                .where(ActionPlanRow.tenant_id == tenant)
                .order_by(ActionPlanRow.created_at.desc())
                .limit(max(1, min(limit, MAX_LIST)))
            ).all()
            for row in rows:
                self._expire_if_due(db, row)
            return [self._view(db, row, events=False) for row in rows]

    # -- lifecycle ----------------------------------------------------------------------------

    def propose(
        self,
        principal: Principal,
        *,
        resource_id: UUID,
        action: str,
        params: dict[str, Any],
        reason: str,
        investigation_id: UUID | None = None,
    ) -> ActionPlan:
        self._require(principal, Role.RESPONDER)
        tenant = principal.tenant_id
        clean_reason = " ".join(reason.split())[:600]
        if len(clean_reason) < 5:
            raise InvalidArtifact("explain why this action is needed")
        try:
            spec, clean = validate(action, params)
        except UnknownAction as error:
            raise NotFound(str(error)) from None
        except ValueError as error:
            raise InvalidArtifact(str(error)) from None
        now = self._clock()
        plan_id = uuid4()
        with tenant_transaction(self._factory, tenant) as db:
            resource = db.scalars(
                select(ResourceRow).where(
                    ResourceRow.tenant_id == tenant, ResourceRow.resource_id == resource_id
                )
            ).one_or_none()
            if resource is None:
                raise NotFound("resource")
            row = ActionPlanRow(
                plan_id=plan_id,
                tenant_id=tenant,
                resource_id=resource_id,
                investigation_id=investigation_id,
                action=spec.name,
                params=clean,
                reason=clean_reason,
                risk=spec.risk.value,
                plan_hash=plan_hash(tenant, plan_id, resource_id, spec.name, clean),
                state=PlanState.PROPOSED.value,
                executor=self._executor.name,
                dry_run={},
                result=None,
                proposed_by=principal.subject,
                approved_by=None,
                created_at=now,
                expires_at=now + PROPOSAL_TTL,
            )
            row.dry_run = self._executor.dry_run(self._spec(db, row))
            db.add(row)
            db.flush()
            self._event(db, row, "proposed", principal.subject, f"{spec.name}: {clean_reason}")
            return self._view(db, row)

    def approve(self, principal: Principal, plan_id: UUID, expected_hash: str) -> ActionPlan:
        self._require(principal, Role.RESPONDER)
        with tenant_transaction(self._factory, principal.tenant_id) as db:
            row = self._row(db, principal.tenant_id, plan_id, lock=True)
            self._expire_if_due(db, row)
            if row.state != PlanState.PROPOSED.value:
                raise Conflict(f"plan is {row.state}; only proposed plans can be approved")
            if row.proposed_by == principal.subject:
                raise Forbidden("the person who proposed cannot approve (four eyes)")
            if expected_hash != row.plan_hash:
                raise Conflict("plan hash does not match; review the current plan again")
            now = self._clock()
            row.state = PlanState.APPROVED.value
            row.approved_by = principal.subject
            row.approved_at = now
            row.expires_at = now + APPROVAL_TTL
            self._event(db, row, "approved", principal.subject, f"hash {row.plan_hash[:12]}")
            return self._view(db, row)

    def reject(self, principal: Principal, plan_id: UUID, note: str = "") -> ActionPlan:
        return self._close(principal, plan_id, PlanState.REJECTED, note or "rejeitado")

    def cancel(self, principal: Principal, plan_id: UUID) -> ActionPlan:
        return self._close(principal, plan_id, PlanState.CANCELLED, "cancelado")

    def _close(
        self, principal: Principal, plan_id: UUID, state: PlanState, note: str
    ) -> ActionPlan:
        self._require(principal, Role.RESPONDER)
        with tenant_transaction(self._factory, principal.tenant_id) as db:
            row = self._row(db, principal.tenant_id, plan_id, lock=True)
            self._expire_if_due(db, row)
            if row.state not in OPEN:
                raise Conflict(f"plan is {row.state}")
            row.state = state.value
            row.finished_at = self._clock()
            self._event(db, row, state.value, principal.subject, " ".join(note.split())[:300])
            return self._view(db, row)

    def execute(self, principal: Principal, plan_id: UUID, expected_hash: str) -> ActionPlan:
        self._require(principal, Role.RESPONDER)
        tenant = principal.tenant_id
        with tenant_transaction(self._factory, tenant) as db:
            row = self._row(db, tenant, plan_id, lock=True)
            self._expire_if_due(db, row)
            blocked = None
            if row.state == PlanState.EXPIRED.value:
                blocked = "approval expired; propose and approve again"
            elif row.state != PlanState.APPROVED.value:
                raise Conflict(f"plan is {row.state}; only approved plans can run")
            elif expected_hash != row.plan_hash:
                raise Conflict("plan hash does not match the approved plan")
            elif self._is_shadow(tenant):
                self._event(db, row, "blocked", principal.subject, "cliente em modo shadow")
                blocked = "tenant is in shadow mode: actions are recorded, never executed"
            else:
                row.state = PlanState.EXECUTING.value
                try:
                    db.flush()  # one executing plan per resource (partial unique index)
                except IntegrityError as error:
                    if lock_conflict(error):
                        raise Conflict("another action is running on this resource") from None
                    raise
                self._event(db, row, "executing", principal.subject, row.executor)
        if blocked:
            raise Conflict(blocked)
        return self._run(principal, plan_id)

    def _run(self, principal: Principal, plan_id: UUID) -> ActionPlan:
        tenant = principal.tenant_id
        with tenant_transaction(self._factory, tenant) as db:
            spec = self._spec(db, self._row(db, tenant, plan_id))
        outcome: dict[str, Any]
        try:
            outcome = {"execute": self._executor.execute(spec)}
            check = self._executor.verify(spec)
            outcome["verify"] = check
            final = PlanState.SUCCEEDED if check.get("ok") else PlanState.VERIFY_FAILED
        except Exception as error:  # executor failures become plan state
            outcome = {"error": type(error).__name__}
            final = PlanState.FAILED
        with tenant_transaction(self._factory, tenant) as db:
            row = self._row(db, tenant, plan_id, lock=True)
            row.state = final.value
            row.result = outcome
            row.finished_at = self._clock()
            detail = {
                PlanState.SUCCEEDED: "executado e verificado",
                PlanState.VERIFY_FAILED: "verificacao falhou; desfazer: "
                + ACTIONS[row.action].undo,
                PlanState.FAILED: "execucao falhou; nada foi verificado",
            }[final]
            self._event(db, row, final.value, "luma", detail)
            return self._view(db, row)


def lock_conflict(error: IntegrityError) -> bool:
    return "ux_action_plans_one_running_per_resource" in str(error.orig)

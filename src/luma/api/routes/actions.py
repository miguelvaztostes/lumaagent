"""Action controller API: catalog, propose, approve, reject, cancel, execute, audit."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from luma.actions import ACTIONS, ActionPlan, ActionService
from luma.api.routes.workspace import STATUS_BY_ERROR, Caller
from luma.modes import InvalidArtifact
from luma.workspace import Conflict, NotFound, WorkspaceError

router = APIRouter(prefix="/v1/actions", tags=["actions"])
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


def get_actions(request: Request) -> ActionService:
    service: ActionService | None = getattr(request.app.state, "action_service", None)
    if service is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "actions are not configured")
    return service


Actions = Annotated[ActionService, Depends(get_actions)]


async def _call(function: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return await run_in_threadpool(function, *args, **kwargs)
    except WorkspaceError as error:
        code = STATUS_BY_ERROR.get(type(error), 400)
        # Conflict and not-found messages here carry no tenant data and tell the
        # operator what to do next (expired, shadow, lock, hash mismatch).
        detail = str(error) if isinstance(error, (Conflict, NotFound)) else "forbidden"
        raise HTTPException(code, detail) from None
    except InvalidArtifact as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None


class CatalogItem(BaseModel):
    action: str
    title: str
    risk: str
    undo: str
    params: dict[str, Any]


@router.get("/catalog", response_model=list[CatalogItem])
async def catalog(_: Caller) -> list[CatalogItem]:
    return [
        CatalogItem(
            action=spec.name,
            title=spec.title,
            risk=spec.risk.value,
            undo=spec.undo,
            params=spec.params.model_json_schema(),
        )
        for spec in ACTIONS.values()
    ]


class ProposeBody(BaseModel):
    model_config = {"extra": "forbid"}

    resource_id: UUID
    action: Annotated[str, Field(min_length=1, max_length=48)]
    params: dict[str, Any]
    reason: Annotated[str, Field(min_length=5, max_length=600)]
    investigation_id: UUID | None = None


class HashBody(BaseModel):
    model_config = {"extra": "forbid"}

    plan_hash: Hash


class RejectBody(BaseModel):
    model_config = {"extra": "forbid"}

    note: Annotated[str, Field(max_length=300)] = ""


@router.post("", response_model=ActionPlan, status_code=201)
async def propose(body: ProposeBody, caller: Caller, service: Actions) -> ActionPlan:
    result: ActionPlan = await _call(
        service.propose,
        caller,
        resource_id=body.resource_id,
        action=body.action,
        params=body.params,
        reason=body.reason,
        investigation_id=body.investigation_id,
    )
    return result


@router.get("", response_model=list[ActionPlan])
async def list_plans(
    caller: Caller, service: Actions, limit: Annotated[int, Query(ge=1, le=100)] = 50
) -> list[ActionPlan]:
    result: list[ActionPlan] = await _call(service.list, caller, limit)
    return result


@router.get("/{plan_id}", response_model=ActionPlan)
async def get_plan(plan_id: UUID, caller: Caller, service: Actions) -> ActionPlan:
    result: ActionPlan = await _call(service.get, caller, plan_id)
    return result


@router.post("/{plan_id}/approve", response_model=ActionPlan)
async def approve(plan_id: UUID, body: HashBody, caller: Caller, service: Actions) -> ActionPlan:
    result: ActionPlan = await _call(service.approve, caller, plan_id, body.plan_hash)
    return result


@router.post("/{plan_id}/reject", response_model=ActionPlan)
async def reject(plan_id: UUID, body: RejectBody, caller: Caller, service: Actions) -> ActionPlan:
    result: ActionPlan = await _call(service.reject, caller, plan_id, body.note)
    return result


@router.post("/{plan_id}/cancel", response_model=ActionPlan)
async def cancel(plan_id: UUID, caller: Caller, service: Actions) -> ActionPlan:
    result: ActionPlan = await _call(service.cancel, caller, plan_id)
    return result


@router.post("/{plan_id}/execute", response_model=ActionPlan)
async def execute(plan_id: UUID, body: HashBody, caller: Caller, service: Actions) -> ActionPlan:
    result: ActionPlan = await _call(service.execute, caller, plan_id, body.plan_hash)
    return result

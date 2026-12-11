"""Workspace API: investigations, timeline, evidence, cancellation and feedback."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from luma.api.auth import Authenticator
from luma.domain import InvestigationState
from luma.workspace import (
    Conflict,
    EvidenceView,
    Feedback,
    FeedbackInput,
    Forbidden,
    InvestigationDetail,
    InvestigationSummary,
    NotFound,
    Outcome,
    Principal,
    TimelineEntry,
    Verdict,
    WorkspaceError,
    WorkspaceService,
)
from luma.workspace.ask import Answer, AskService, AskUnavailable

router = APIRouter(prefix="/v1/investigations", tags=["workspace"])

STATUS_BY_ERROR: dict[type[WorkspaceError], int] = {
    Forbidden: status.HTTP_403_FORBIDDEN,
    NotFound: status.HTTP_404_NOT_FOUND,
    Conflict: status.HTTP_409_CONFLICT,
}
DETAIL_BY_ERROR: dict[type[WorkspaceError], str] = {
    Forbidden: "forbidden",
    NotFound: "not found",
    Conflict: "conflict with the investigation state",
}


def get_workspace(request: Request) -> WorkspaceService:
    service: WorkspaceService | None = getattr(request.app.state, "workspace_service", None)
    if service is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "workspace is not configured")
    return service


def get_principal(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    authenticator: Authenticator | None = getattr(request.app.state, "authenticator", None)
    if authenticator is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "authentication is not configured")
    scheme, _, token = (authorization or "").partition(" ")
    principal = authenticator.authenticate(token.strip()) if scheme == "Bearer" else None
    if principal is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


Service = Annotated[WorkspaceService, Depends(get_workspace)]
Caller = Annotated[Principal, Depends(get_principal)]


def _raise(error: WorkspaceError) -> HTTPException:
    kind = type(error)
    return HTTPException(STATUS_BY_ERROR.get(kind, 400), DETAIL_BY_ERROR.get(kind, "rejected"))


class CreateInvestigation(BaseModel):
    model_config = {"extra": "forbid"}

    resource_id: UUID
    incident_id: Annotated[str, Field(min_length=1, max_length=256)] | None = None


class FeedbackBody(BaseModel):
    model_config = {"extra": "forbid"}

    verdict: Verdict
    outcome: Outcome = Outcome.UNKNOWN
    actual_cause: Annotated[str, Field(min_length=1, max_length=2_000)] | None = None
    action_taken: Annotated[str, Field(min_length=1, max_length=2_000)] | None = None


class CancelResponse(BaseModel):
    investigation_id: UUID
    state: InvestigationState


@router.get("", response_model=list[InvestigationSummary])
async def list_investigations(
    service: Service,
    principal: Caller,
    state: InvestigationState | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[InvestigationSummary]:
    try:
        return await run_in_threadpool(
            service.list_investigations, principal, state=state, limit=limit
        )
    except WorkspaceError as error:
        raise _raise(error) from None


@router.post("", response_model=InvestigationSummary, status_code=status.HTTP_202_ACCEPTED)
async def create_investigation(
    body: CreateInvestigation, service: Service, principal: Caller
) -> InvestigationSummary:
    try:
        return await run_in_threadpool(
            service.create,
            principal,
            resource_id=body.resource_id,
            incident_id=body.incident_id,
        )
    except WorkspaceError as error:
        raise _raise(error) from None


@router.get("/{investigation_id}", response_model=InvestigationDetail)
async def get_investigation(
    investigation_id: UUID, service: Service, principal: Caller
) -> InvestigationDetail:
    try:
        return await run_in_threadpool(service.detail, principal, investigation_id)
    except WorkspaceError as error:
        raise _raise(error) from None


@router.get("/{investigation_id}/timeline", response_model=list[TimelineEntry])
async def get_timeline(
    investigation_id: UUID, service: Service, principal: Caller
) -> list[TimelineEntry]:
    try:
        return await run_in_threadpool(service.timeline, principal, investigation_id)
    except WorkspaceError as error:
        raise _raise(error) from None


@router.get("/{investigation_id}/evidence", response_model=list[EvidenceView])
async def get_evidence(
    investigation_id: UUID, service: Service, principal: Caller
) -> list[EvidenceView]:
    try:
        return await run_in_threadpool(service.evidence, principal, investigation_id)
    except WorkspaceError as error:
        raise _raise(error) from None


@router.post("/{investigation_id}/cancel", response_model=CancelResponse)
async def cancel_investigation(
    investigation_id: UUID, service: Service, principal: Caller
) -> CancelResponse:
    try:
        state = await run_in_threadpool(service.cancel, principal, investigation_id)
    except WorkspaceError as error:
        raise _raise(error) from None
    return CancelResponse(investigation_id=investigation_id, state=state)


@router.post(
    "/{investigation_id}/feedback",
    response_model=Feedback,
    status_code=status.HTTP_201_CREATED,
)
async def give_feedback(
    investigation_id: UUID, body: FeedbackBody, service: Service, principal: Caller
) -> Feedback:
    data = FeedbackInput.model_validate(body.model_dump(), strict=False)
    try:
        return await run_in_threadpool(service.give_feedback, principal, investigation_id, data)
    except WorkspaceError as error:
        raise _raise(error) from None


class AskBody(BaseModel):
    model_config = {"extra": "forbid"}

    question: str = Field(min_length=3, max_length=500)


def get_ask(request: Request) -> AskService:
    service: AskService | None = getattr(request.app.state, "ask_service", None)
    if service is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "ask is not configured")
    return service


@router.post("/{investigation_id}/ask", response_model=Answer)
async def ask(
    investigation_id: UUID,
    body: AskBody,
    principal: Caller,
    service: Annotated[AskService, Depends(get_ask)],
) -> Answer:
    try:
        return await run_in_threadpool(service.ask, principal, investigation_id, body.question)
    except WorkspaceError as error:
        raise _raise(error) from None
    except AskUnavailable:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "the model could not answer now"
        ) from None

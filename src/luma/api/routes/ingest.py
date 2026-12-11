"""Webhook entrypoint of the Event Gateway."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from luma.ingestion import (
    MAX_BODY_BYTES,
    AuthenticationFailed,
    IngestionError,
    IngestionService,
    NonceConflict,
    PayloadRejected,
    SignedRequest,
    TenantUnavailable,
    UnknownResource,
)
from luma.telemetry import observe_ingest

router = APIRouter(prefix="/v1/ingest", tags=["ingestion"])

STATUS_BY_ERROR: dict[type[IngestionError], int] = {
    AuthenticationFailed: status.HTTP_401_UNAUTHORIZED,
    TenantUnavailable: status.HTTP_403_FORBIDDEN,
    NonceConflict: status.HTTP_409_CONFLICT,
    PayloadRejected: 422,
    UnknownResource: 422,
}


class IngestedEventResponse(BaseModel):
    source_event_id: str
    event_id: UUID
    investigation_id: UUID | None
    duplicate: bool


class IngestResponse(BaseModel):
    integration_id: UUID
    events: list[IngestedEventResponse]


def get_ingestion_service(request: Request) -> IngestionService:
    service: IngestionService | None = getattr(request.app.state, "ingestion_service", None)
    if service is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "ingestion is not configured")
    return service


async def read_bounded_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > MAX_BODY_BYTES):
        raise HTTPException(413, "payload too large")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(413, "payload too large")
    return bytes(body)


@router.post(
    "/{integration_id}",
    response_model=IngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def ingest_event(
    integration_id: UUID,
    request: Request,
    service: Annotated[IngestionService, Depends(get_ingestion_service)],
    x_luma_timestamp: Annotated[str | None, Header()] = None,
    x_luma_nonce: Annotated[str | None, Header()] = None,
    x_luma_signature: Annotated[str | None, Header()] = None,
) -> IngestResponse:
    """Accept one signed webhook delivery. Tenant and resource are resolved server-side."""
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "expected application/json")
    body = await read_bounded_body(request)
    signed = SignedRequest(
        timestamp=x_luma_timestamp,
        nonce=x_luma_nonce,
        signature=x_luma_signature,
        body=body,
    )
    try:
        result = await run_in_threadpool(service.ingest, integration_id, signed)
    except IngestionError as error:
        observe_ingest("rejected")
        raise HTTPException(
            STATUS_BY_ERROR.get(type(error), status.HTTP_400_BAD_REQUEST),
            error.public_message,
        ) from None
    for event in result.events:
        observe_ingest("duplicate" if event.duplicate else "accepted")
    return IngestResponse(
        integration_id=result.integration_id,
        events=[
            IngestedEventResponse(
                source_event_id=event.source_event_id,
                event_id=event.event_id,
                investigation_id=event.investigation_id,
                duplicate=event.duplicate,
            )
            for event in result.events
        ],
    )

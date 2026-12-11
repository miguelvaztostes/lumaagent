"""Modes API: catalog, work sessions, versioned artifacts with review, maturity trail."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, ValidationError

from luma.api.routes.workspace import Caller, _raise
from luma.automation import AutomationService, Procedure
from luma.business import BusinessService
from luma.delivery import Cloud, DeliveryService
from luma.discovery import DiscoveryResult, DiscoveryService, RepositorySnapshot
from luma.modes import (
    CATALOG,
    MEDIA_TYPES,
    TRAIL,
    ArtifactKind,
    ArtifactVersion,
    DraftInput,
    InvalidArtifact,
    Mode,
    ModesService,
    Stage,
    StageStatus,
    Trail,
    WorkSession,
)
from luma.observability import ObservabilityService, Thresholds
from luma.postmortem import PostmortemService
from luma.slo import Backtest, Sample, SloService, SloTargets, backtest
from luma.workspace import WorkspaceError

router = APIRouter(prefix="/v1", tags=["modes"])


def get_modes(request: Request) -> ModesService:
    service: ModesService | None = getattr(request.app.state, "modes_service", None)
    if service is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "modes are not configured")
    return service


Service = Annotated[ModesService, Depends(get_modes)]


async def _call(function: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return await run_in_threadpool(function, *args, **kwargs)
    except WorkspaceError as error:
        raise _raise(error) from None
    except (InvalidArtifact, ValidationError) as error:
        detail = str(error) if isinstance(error, InvalidArtifact) else "invalid input"
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail) from None


class ModeView(BaseModel):
    mode: Mode
    title: str
    goal: str
    artifacts: list[ArtifactKind]


class StageView(BaseModel):
    stage: Stage
    order: int
    title: str
    done_when: str
    mode: Mode


class Catalog(BaseModel):
    modes: list[ModeView]
    trail: list[StageView]


@router.get("/modes", response_model=Catalog)
def catalog(_: Caller) -> Catalog:
    return Catalog(
        modes=[
            ModeView(mode=s.mode, title=s.title, goal=s.goal, artifacts=sorted(s.artifacts))
            for s in CATALOG.values()
        ],
        trail=[
            StageView(
                stage=s.stage, order=s.order, title=s.title, done_when=s.done_when, mode=s.mode
            )
            for s in TRAIL
        ],
    )


class CreateSession(BaseModel):
    model_config = {"extra": "forbid"}

    mode: Mode
    title: Annotated[str, Field(min_length=1, max_length=160)]
    service_id: UUID | None = None


@router.post("/sessions", response_model=WorkSession, status_code=201)
async def create_session(body: CreateSession, caller: Caller, service: Service) -> WorkSession:
    result: WorkSession = await _call(
        service.create_session, caller, body.mode, body.title, body.service_id
    )
    return result


@router.get("/sessions", response_model=list[WorkSession])
async def list_sessions(caller: Caller, service: Service) -> list[WorkSession]:
    result: list[WorkSession] = await _call(service.list_sessions, caller)
    return result


@router.post("/sessions/{session_id}/close", response_model=WorkSession)
async def close_session(session_id: UUID, caller: Caller, service: Service) -> WorkSession:
    result: WorkSession = await _call(service.close_session, caller, session_id)
    return result


class DraftBody(BaseModel):
    model_config = {"extra": "forbid"}

    kind: ArtifactKind
    name: str
    content: str
    sources: list[str] = []
    gaps: list[str] = []


@router.get("/sessions/{session_id}/artifacts", response_model=list[ArtifactVersion])
async def list_artifacts(
    session_id: UUID, caller: Caller, service: Service
) -> list[ArtifactVersion]:
    result: list[ArtifactVersion] = await _call(service.artifacts, caller, session_id)
    return result


@router.post("/sessions/{session_id}/artifacts", response_model=ArtifactVersion, status_code=201)
async def add_draft(
    session_id: UUID, body: DraftBody, caller: Caller, service: Service
) -> ArtifactVersion:
    def build() -> DraftInput:
        return DraftInput.model_validate(body.model_dump(), strict=False)

    draft = await _call(build)
    result: ArtifactVersion = await _call(service.add_draft, caller, session_id, draft)
    return result


@router.get("/artifacts/{artifact_id}", response_model=ArtifactVersion)
async def get_version(
    artifact_id: UUID,
    caller: Caller,
    service: Service,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> ArtifactVersion:
    result: ArtifactVersion = await _call(service.version, caller, artifact_id, version)
    return result


@router.get("/artifacts/{artifact_id}/download", response_class=PlainTextResponse)
async def download(
    artifact_id: UUID,
    caller: Caller,
    service: Service,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> PlainTextResponse:
    found: ArtifactVersion = await _call(service.version, caller, artifact_id, version)
    filename = found.name.rsplit("/", 1)[-1]
    return PlainTextResponse(
        found.content or "",
        media_type=MEDIA_TYPES[found.kind].value,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "X-Luma-Artifact-Status": found.status.value,
            "X-Luma-Artifact-Sha256": found.sha256,
        },
    )


class ReviewBody(BaseModel):
    model_config = {"extra": "forbid"}

    approve: bool
    note: Annotated[str | None, Field(max_length=2000)] = None


@router.post("/artifacts/{artifact_id}/versions/{version}/review", response_model=ArtifactVersion)
async def review(
    artifact_id: UUID,
    version: Annotated[int, Path(ge=1)],
    body: ReviewBody,
    caller: Caller,
    service: Service,
) -> ArtifactVersion:
    result: ArtifactVersion = await _call(
        service.review, caller, artifact_id, version, approve=body.approve, note=body.note
    )
    return result


@router.get("/services/{service_id}/trail", response_model=Trail)
async def trail(service_id: UUID, caller: Caller, service: Service) -> Trail:
    result: Trail = await _call(service.trail, caller, service_id)
    return result


class StageBody(BaseModel):
    model_config = {"extra": "forbid"}

    status: StageStatus
    note: Annotated[str | None, Field(max_length=2000)] = None
    evidence: Annotated[list[UUID], Field(max_length=20)] = []


@router.put("/services/{service_id}/trail/{stage}", response_model=Trail)
async def set_stage(
    service_id: UUID, stage: Stage, body: StageBody, caller: Caller, service: Service
) -> Trail:
    result: Trail = await _call(
        service.set_stage,
        caller,
        service_id,
        stage,
        body.status,
        note=body.note,
        evidence=body.evidence,
    )
    return result


# -- discovery ---------------------------------------------------------------------------------


def get_discovery(request: Request) -> DiscoveryService:
    service: DiscoveryService | None = getattr(request.app.state, "discovery_service", None)
    if service is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "discovery is not configured")
    return service


Discovery = Annotated[DiscoveryService, Depends(get_discovery)]


class DiscoveryView(BaseModel):
    service_map: ArtifactVersion
    journey_map: ArtifactVersion
    gaps: list[str]
    model_used: bool


@router.post("/sessions/{session_id}/discovery", response_model=DiscoveryView, status_code=201)
async def run_discovery(
    session_id: UUID, body: dict[str, Any], caller: Caller, discovery: Discovery
) -> DiscoveryView:
    def parse() -> RepositorySnapshot:
        return RepositorySnapshot.model_validate(body, strict=False)

    snapshot: RepositorySnapshot = await _call(parse)
    result: DiscoveryResult = await _call(discovery.run, caller, session_id, snapshot)
    return DiscoveryView(
        service_map=result.service_map,
        journey_map=result.journey_map,
        gaps=list(result.gaps),
        model_used=result.model_used,
    )


class ImportedServices(BaseModel):
    created: list[str]


@router.post("/artifacts/{artifact_id}/import-services", response_model=ImportedServices)
async def import_services(
    artifact_id: UUID, caller: Caller, discovery: Discovery
) -> ImportedServices:
    created: list[str] = await _call(discovery.import_services, caller, artifact_id)
    return ImportedServices(created=created)


# -- technical observability ------------------------------------------------------------------


def get_observability(request: Request) -> ObservabilityService:
    service: ObservabilityService | None = getattr(request.app.state, "observability_service", None)
    if service is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "observability is not configured")
    return service


class ObservabilityBody(BaseModel):
    model_config = {"extra": "forbid"}

    service_map_artifact_id: UUID
    error_ratio: Annotated[float, Field(gt=0, lt=1)] = 0.05
    latency_p95_seconds: Annotated[float, Field(gt=0, le=120)] = 1.0
    for_minutes: Annotated[int, Field(ge=1, le=120)] = 10


@router.post(
    "/sessions/{session_id}/observability",
    response_model=list[ArtifactVersion],
    status_code=201,
)
async def run_observability(
    session_id: UUID,
    body: ObservabilityBody,
    caller: Caller,
    service: Annotated[ObservabilityService, Depends(get_observability)],
) -> list[ArtifactVersion]:
    thresholds = Thresholds(body.error_ratio, body.latency_p95_seconds, body.for_minutes)
    result: list[ArtifactVersion] = await _call(
        service.generate, caller, session_id, body.service_map_artifact_id, thresholds
    )
    return result


# -- SLO and availability ---------------------------------------------------------------------


def get_slo(request: Request) -> SloService:
    service: SloService | None = getattr(request.app.state, "slo_service", None)
    if service is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "slo mode is not configured")
    return service


class SloBody(BaseModel):
    model_config = {"extra": "forbid"}

    journey_map_artifact_id: UUID
    availability: Annotated[float, Field(gt=0.5, lt=1)] = 0.995
    latency: Annotated[float, Field(gt=0.5, lt=1)] = 0.99
    latency_threshold_seconds: Annotated[float, Field(gt=0, le=60)] = 0.5
    window_days: Annotated[int, Field(ge=7, le=90)] = 30


@router.post("/sessions/{session_id}/slo", response_model=list[ArtifactVersion], status_code=201)
async def run_slo(
    session_id: UUID,
    body: SloBody,
    caller: Caller,
    service: Annotated[SloService, Depends(get_slo)],
) -> list[ArtifactVersion]:
    targets = SloTargets(
        body.availability, body.latency, body.latency_threshold_seconds, body.window_days
    )
    result: list[ArtifactVersion] = await _call(
        service.generate, caller, session_id, body.journey_map_artifact_id, targets
    )
    return result


class SampleBody(BaseModel):
    model_config = {"extra": "forbid"}

    at: datetime
    good: Annotated[float, Field(ge=0)]
    total: Annotated[float, Field(ge=0)]


class BacktestBody(BaseModel):
    model_config = {"extra": "forbid"}

    target: Annotated[float, Field(gt=0.5, lt=1)]
    samples: Annotated[list[SampleBody], Field(min_length=1, max_length=50_000)]


class FiringView(BaseModel):
    at: datetime
    severity: str
    factor: float


class BacktestView(BaseModel):
    sli: float | None
    target: float
    budget_remaining: float | None
    bad_events: float
    valid_events: float
    first_page: datetime | None
    samples_without_data: int
    firings: list[FiringView]


@router.post("/slo/backtest", response_model=BacktestView)
async def run_backtest(body: BacktestBody, _: Caller) -> BacktestView:
    def compute() -> Backtest:
        try:
            return backtest([Sample(s.at, s.good, s.total) for s in body.samples], body.target)
        except ValueError as error:
            raise InvalidArtifact(str(error)) from None

    result: Backtest = await _call(compute)
    return BacktestView(
        sli=result.sli,
        target=result.target,
        budget_remaining=result.budget_remaining,
        bad_events=result.bad_events,
        valid_events=result.valid_events,
        first_page=result.first_page,
        samples_without_data=result.samples_without_data,
        firings=[FiringView(at=f.at, severity=f.severity, factor=f.factor) for f in result.firings],
    )


# -- postmortem --------------------------------------------------------------------------------


def get_postmortem(request: Request) -> PostmortemService:
    service: PostmortemService | None = getattr(request.app.state, "postmortem_service", None)
    if service is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "postmortem mode is not configured"
        )
    return service


class PostmortemBody(BaseModel):
    model_config = {"extra": "forbid"}

    investigation_id: UUID


@router.post(
    "/sessions/{session_id}/postmortem", response_model=list[ArtifactVersion], status_code=201
)
async def run_postmortem(
    session_id: UUID,
    body: PostmortemBody,
    caller: Caller,
    service: Annotated[PostmortemService, Depends(get_postmortem)],
) -> list[ArtifactVersion]:
    result: list[ArtifactVersion] = await _call(
        service.generate, caller, session_id, body.investigation_id
    )
    return result


# -- business observability --------------------------------------------------------------------


def get_business(request: Request) -> BusinessService:
    service: BusinessService | None = getattr(request.app.state, "business_service", None)
    if service is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "business observability mode is not configured"
        )
    return service


class BusinessBody(BaseModel):
    model_config = {"extra": "forbid"}

    journey_map_artifact_id: UUID
    slo_spec_artifact_id: UUID | None = None


@router.post(
    "/sessions/{session_id}/business", response_model=list[ArtifactVersion], status_code=201
)
async def run_business(
    session_id: UUID,
    body: BusinessBody,
    caller: Caller,
    service: Annotated[BusinessService, Depends(get_business)],
) -> list[ArtifactVersion]:
    result: list[ArtifactVersion] = await _call(
        service.generate,
        caller,
        session_id,
        body.journey_map_artifact_id,
        body.slo_spec_artifact_id,
    )
    return result


# -- automation and toil -----------------------------------------------------------------------


def get_automation(request: Request) -> AutomationService:
    service: AutomationService | None = getattr(request.app.state, "automation_service", None)
    if service is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "automation mode is not configured"
        )
    return service


Automation = Annotated[AutomationService, Depends(get_automation)]


class ToilBody(BaseModel):
    model_config = {"extra": "forbid"}

    days: Annotated[int, Field(ge=1, le=90)] = 30


@router.post(
    "/sessions/{session_id}/automation/toil",
    response_model=list[ArtifactVersion],
    status_code=201,
)
async def run_toil(
    session_id: UUID, body: ToilBody, caller: Caller, service: Automation
) -> list[ArtifactVersion]:
    result: list[ArtifactVersion] = await _call(service.inventory, caller, session_id, body.days)
    return result


@router.post(
    "/sessions/{session_id}/automation/procedure",
    response_model=list[ArtifactVersion],
    status_code=201,
)
async def run_procedure(
    session_id: UUID, body: dict[str, Any], caller: Caller, service: Automation
) -> list[ArtifactVersion]:
    def parse() -> Procedure:
        return Procedure.model_validate(body, strict=False)

    procedure: Procedure = await _call(parse)
    result: list[ArtifactVersion] = await _call(service.procedure, caller, session_id, procedure)
    return result


# -- CI/CD and infrastructure as code -----------------------------------------------------------


def get_delivery(request: Request) -> DeliveryService:
    service: DeliveryService | None = getattr(request.app.state, "delivery_service", None)
    if service is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "delivery modes are not configured"
        )
    return service


Delivery = Annotated[DeliveryService, Depends(get_delivery)]


def _snapshot(body: dict[str, Any]) -> RepositorySnapshot:
    return RepositorySnapshot.model_validate(body, strict=False)


@router.post(
    "/sessions/{session_id}/cicd/review", response_model=list[ArtifactVersion], status_code=201
)
async def run_pipeline_review(
    session_id: UUID, body: dict[str, Any], caller: Caller, service: Delivery
) -> list[ArtifactVersion]:
    snapshot: RepositorySnapshot = await _call(_snapshot, body)
    result: list[ArtifactVersion] = await _call(
        service.review_pipelines, caller, session_id, snapshot
    )
    return result


class PipelineBody(BaseModel):
    model_config = {"extra": "forbid"}

    service_map_artifact_id: UUID


@router.post(
    "/sessions/{session_id}/cicd/pipeline", response_model=list[ArtifactVersion], status_code=201
)
async def run_pipeline(
    session_id: UUID, body: PipelineBody, caller: Caller, service: Delivery
) -> list[ArtifactVersion]:
    result: list[ArtifactVersion] = await _call(
        service.propose_pipeline, caller, session_id, body.service_map_artifact_id
    )
    return result


@router.post(
    "/sessions/{session_id}/iac/review", response_model=list[ArtifactVersion], status_code=201
)
async def run_iac_review(
    session_id: UUID, body: dict[str, Any], caller: Caller, service: Delivery
) -> list[ArtifactVersion]:
    snapshot: RepositorySnapshot = await _call(_snapshot, body)
    result: list[ArtifactVersion] = await _call(service.review_iac, caller, session_id, snapshot)
    return result


class BaselineBody(BaseModel):
    model_config = {"extra": "forbid"}
    cloud: Cloud = Cloud.CUSTOM


@router.post(
    "/sessions/{session_id}/iac/baseline", response_model=list[ArtifactVersion], status_code=201
)
async def run_terraform_baseline(
    session_id: UUID, caller: Caller, service: Delivery, body: BaselineBody | None = None
) -> list[ArtifactVersion]:
    cloud = body.cloud if body is not None else Cloud.CUSTOM
    result: list[ArtifactVersion] = await _call(
        service.terraform_baseline, caller, session_id, cloud
    )
    return result

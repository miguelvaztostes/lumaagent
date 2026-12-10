"""Side-effect-free service probes."""

from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from luma import __version__

router = APIRouter(tags=["system"])


class ServiceStatus(BaseModel):
    """Public status returned by health probes."""

    service: Literal["luma"] = "luma"
    status: Literal["ok", "ready", "not_ready"]
    version: str = __version__


@router.get("/health", response_model=ServiceStatus)
def health() -> ServiceStatus:
    """Report process liveness without checking dependencies."""
    return ServiceStatus(status="ok")


@router.get("/ready", response_model=ServiceStatus)
def ready(request: Request) -> ServiceStatus | JSONResponse:
    """Ready when every configured dependency answers. Details never leave the process."""
    probe = getattr(request.app.state, "readiness", None)
    if probe is not None and not probe():
        return JSONResponse(ServiceStatus(status="not_ready").model_dump(), status_code=503)
    return ServiceStatus(status="ready")


"""Side-effect-free service probes and the metrics endpoint."""

import hmac
import os
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from luma import __version__
from luma.telemetry import render
from luma.telemetry.metrics import CONTENT_TYPE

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


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request) -> Response:
    """Prometheus metrics. Disabled unless ``LUMA_METRICS_TOKEN`` is set; then Bearer required."""
    expected = os.getenv("LUMA_METRICS_TOKEN", "")
    if len(expected) < 32:
        return Response(status_code=404)
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme != "Bearer" or not hmac.compare_digest(token.strip(), expected):
        return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
    return Response(render(), media_type=CONTENT_TYPE, headers={"Cache-Control": "no-store"})

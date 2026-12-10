"""Side-effect-free service probes."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from luma import __version__

router = APIRouter(tags=["system"])


class ServiceStatus(BaseModel):
    """Public status returned by health probes."""

    service: Literal["luma"] = "luma"
    status: Literal["ok", "ready"]
    version: str = __version__


@router.get("/health", response_model=ServiceStatus)
def health() -> ServiceStatus:
    """Report process liveness without checking dependencies."""
    return ServiceStatus(status="ok")


@router.get("/ready", response_model=ServiceStatus)
def ready() -> ServiceStatus:
    """Report readiness for the dependency-free foundation."""
    return ServiceStatus(status="ready")


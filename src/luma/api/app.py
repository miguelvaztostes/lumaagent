"""FastAPI application factory."""

from fastapi import FastAPI

from luma import __version__
from luma.api.routes.system import router as system_router


def create_app() -> FastAPI:
    """Create the API without connecting to external systems."""
    application = FastAPI(
        title="Luma",
        summary="Evidence-first SRE investigation agent",
        version=__version__,
    )
    application.include_router(system_router)
    return application


app = create_app()


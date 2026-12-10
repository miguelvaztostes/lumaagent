"""FastAPI application factory."""

import os

from fastapi import FastAPI

from luma import __version__
from luma.api.routes.ingest import router as ingest_router
from luma.api.routes.system import router as system_router
from luma.ingestion import EnvSecretResolver, IngestionService


def _service_from_environment() -> IngestionService | None:
    database_url = os.getenv("LUMA_DATABASE_URL")
    if not database_url:
        return None
    from luma.persistence import build_engine, build_session_factory

    factory = build_session_factory(build_engine(database_url))
    return IngestionService(factory, EnvSecretResolver())


def create_app(ingestion_service: IngestionService | None = None) -> FastAPI:
    """Create the API. Database engines connect lazily; nothing external is called here."""
    application = FastAPI(
        title="Luma",
        summary="Evidence-first SRE investigation agent",
        version=__version__,
    )
    application.state.ingestion_service = ingestion_service or _service_from_environment()
    application.include_router(system_router)
    application.include_router(ingest_router)
    return application


app = create_app()

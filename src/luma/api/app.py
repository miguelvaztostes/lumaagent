"""FastAPI application factory."""

import os

from fastapi import FastAPI

from luma import __version__
from luma.api.auth import Authenticator, TokenRegistry
from luma.api.routes.ingest import router as ingest_router
from luma.api.routes.system import router as system_router
from luma.api.routes.workspace import router as workspace_router
from luma.api.ui import router as ui_router
from luma.ingestion import EnvSecretResolver, IngestionService
from luma.workspace import WorkspaceService


def _service_from_environment() -> IngestionService | None:
    database_url = os.getenv("LUMA_DATABASE_URL")
    if not database_url:
        return None
    from luma.persistence import build_engine, build_session_factory

    factory = build_session_factory(build_engine(database_url))
    return IngestionService(factory, EnvSecretResolver())


def _workspace_from_environment() -> WorkspaceService | None:
    database_url = os.getenv("LUMA_DATABASE_URL")
    if not database_url:
        return None
    from luma.persistence import build_engine, build_session_factory

    return WorkspaceService(build_session_factory(build_engine(database_url)))


def create_app(
    ingestion_service: IngestionService | None = None,
    *,
    workspace_service: WorkspaceService | None = None,
    authenticator: Authenticator | None = None,
) -> FastAPI:
    """Create the API. Database engines connect lazily; nothing external is called here."""
    application = FastAPI(
        title="Luma",
        summary="Evidence-first SRE investigation agent",
        version=__version__,
    )
    application.state.ingestion_service = ingestion_service or _service_from_environment()
    application.state.workspace_service = workspace_service or _workspace_from_environment()
    application.state.authenticator = authenticator or TokenRegistry.from_environment()
    application.include_router(system_router)
    application.include_router(ingest_router)
    application.include_router(workspace_router)
    application.include_router(ui_router)
    return application


app = create_app()

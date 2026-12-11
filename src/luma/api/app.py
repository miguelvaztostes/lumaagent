"""FastAPI application factory."""

import logging
import os
from collections.abc import Callable
from uuid import UUID

from fastapi import FastAPI

from luma import __version__
from luma.actions import ActionService, SimulatedExecutor
from luma.api.auth import Authenticator, TokenRegistry
from luma.api.routes.actions import router as actions_router
from luma.api.routes.ingest import router as ingest_router
from luma.api.routes.modes import router as modes_router
from luma.api.routes.system import router as system_router
from luma.api.routes.workspace import router as workspace_router
from luma.api.ui import router as ui_router
from luma.automation import AutomationService
from luma.business import BusinessService
from luma.delivery import DeliveryService
from luma.discovery import DiscoveryService
from luma.evidence.redaction import register_secrets_from_environment
from luma.ingestion import EnvSecretResolver, IngestionService
from luma.modes import ModesService
from luma.observability import ObservabilityService
from luma.postmortem import PostmortemService
from luma.slo import SloService
from luma.telemetry.http import TelemetryMiddleware
from luma.workspace import WorkspaceService
from luma.workspace.ask import AskService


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


LOGGER = logging.getLogger("luma.api")


def _modes_from_environment() -> ModesService | None:
    database_url = os.getenv("LUMA_DATABASE_URL")
    if not database_url:
        return None
    from luma.persistence import build_engine, build_session_factory

    return ModesService(build_session_factory(build_engine(database_url)))


def _shadow_from_environment() -> Callable[[UUID], bool]:
    """Shadow per tenant from the runtime config; without a readable config every tenant
    is shadow, so no action can execute (fail closed)."""
    path = os.getenv("LUMA_RUNTIME_CONFIG")
    if not path:
        return lambda _tenant: True
    from luma.runtime.config import RuntimeConfig

    try:
        config = RuntimeConfig.load(path)
    except (OSError, ValueError):
        LOGGER.warning("runtime config unreadable; actions stay in shadow")
        return lambda _tenant: True
    return config.is_shadow


def _actions_from_environment(modes: ModesService | None) -> ActionService | None:
    if modes is None:
        return None
    return ActionService(modes.factory, SimulatedExecutor(), is_shadow=_shadow_from_environment())


def _discovery_from_environment(modes: ModesService | None) -> DiscoveryService | None:
    database_url = os.getenv("LUMA_DATABASE_URL")
    if not database_url or modes is None:
        return None
    from luma.models import GuardedModelClient, ModelProvider, ModelSettings, build_model_client
    from luma.persistence import build_engine, build_session_factory
    from luma.runtime.sinks import LoggingTraceSink

    settings = ModelSettings.from_env()
    model = None
    if settings.provider is not ModelProvider.FAKE:
        try:
            model = GuardedModelClient(
                build_model_client(settings),
                traces=LoggingTraceSink(),
                timeout_seconds=settings.timeout_seconds,
            )
        except (ValueError, ImportError) as error:  # discovery still works by rules alone
            LOGGER.warning("discovery without model: %s", type(error).__name__)
    return DiscoveryService(build_session_factory(build_engine(database_url)), modes, model=model)


def _ask_from_environment(workspace: WorkspaceService | None) -> AskService | None:
    if workspace is None:
        return None
    from luma.models import GuardedModelClient, ModelProvider, ModelSettings, build_model_client
    from luma.runtime.sinks import LoggingTraceSink

    settings = ModelSettings.from_env()
    if settings.provider is ModelProvider.FAKE:
        return None
    try:
        model = GuardedModelClient(
            build_model_client(settings),
            traces=LoggingTraceSink(),
            timeout_seconds=settings.timeout_seconds,
        )
    except (ValueError, ImportError) as error:
        LOGGER.warning("ask disabled: %s", type(error).__name__)
        return None
    return AskService(workspace, model)


def _readiness_from_environment() -> Callable[[], bool] | None:
    database_url = os.getenv("LUMA_DATABASE_URL")
    if not database_url:
        return None
    from sqlalchemy import text

    from luma.persistence import build_engine

    engine = build_engine(database_url)

    def probe() -> bool:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return True
        except Exception as error:  # readiness must answer, never raise
            LOGGER.warning("readiness: database unavailable (%s)", type(error).__name__)
            return False

    return probe


def create_app(
    ingestion_service: IngestionService | None = None,
    *,
    workspace_service: WorkspaceService | None = None,
    authenticator: Authenticator | None = None,
    readiness: Callable[[], bool] | None = None,
    modes_service: ModesService | None = None,
    discovery_service: DiscoveryService | None = None,
    observability_service: ObservabilityService | None = None,
    slo_service: SloService | None = None,
    postmortem_service: PostmortemService | None = None,
    business_service: BusinessService | None = None,
    automation_service: AutomationService | None = None,
    delivery_service: DeliveryService | None = None,
    action_service: ActionService | None = None,
    ask_service: AskService | None = None,
) -> FastAPI:
    """Create the API. Database engines connect lazily; nothing external is called here."""
    application = FastAPI(
        title="Luma",
        summary="Evidence-first SRE investigation agent",
        version=__version__,
    )
    register_secrets_from_environment(os.environ)
    application.state.ingestion_service = ingestion_service or _service_from_environment()
    application.state.workspace_service = workspace_service or _workspace_from_environment()
    application.state.authenticator = authenticator or TokenRegistry.from_environment()
    application.state.readiness = readiness or _readiness_from_environment()
    application.state.modes_service = modes_service or _modes_from_environment()
    application.state.discovery_service = discovery_service or _discovery_from_environment(
        application.state.modes_service
    )
    modes = application.state.modes_service
    application.state.observability_service = observability_service or (
        ObservabilityService(modes) if modes is not None else None
    )
    application.state.slo_service = slo_service or (SloService(modes) if modes else None)
    application.state.business_service = business_service or (
        BusinessService(modes) if modes else None
    )
    application.state.automation_service = automation_service or (
        AutomationService(modes.factory, modes) if modes else None
    )
    application.state.delivery_service = delivery_service or (
        DeliveryService(modes) if modes else None
    )
    application.state.action_service = action_service or _actions_from_environment(modes)
    workspace = application.state.workspace_service
    application.state.postmortem_service = postmortem_service or (
        PostmortemService(modes, workspace) if modes and workspace else None
    )
    application.state.ask_service = ask_service or _ask_from_environment(workspace)
    application.add_middleware(TelemetryMiddleware)
    application.include_router(system_router)
    application.include_router(ingest_router)
    application.include_router(workspace_router)
    application.include_router(modes_router)
    application.include_router(actions_router)
    application.include_router(ui_router)
    return application


app = create_app()

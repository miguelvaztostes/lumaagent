import json
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from luma.api.auth import TokenGrant, TokenRegistry
from luma.models import FakeModelClient
from luma.persistence import ResourceRepository, tenant_transaction
from luma.runtime import RuntimeConfig, build_runtime
from luma.runtime.bootstrap import BootstrapSpec, bootstrap

LAB = Path(__file__).resolve().parents[2] / "deploy" / "lab"
TOKEN = "w" * 48


def spec() -> BootstrapSpec:
    data = json.loads((LAB / "bootstrap.json").read_text(encoding="utf-8"))
    return BootstrapSpec.model_validate(data, strict=False)


def test_bootstrap_is_idempotent_and_writes_only_a_digest(
    database: tuple[Engine, sessionmaker[Session], str], tmp_path: Path
) -> None:
    _, factory, _ = database
    tokens = tmp_path / "state" / "api_tokens.json"
    with pytest.raises(ValueError, match="differ"):
        bootstrap(factory, spec(), workspace_token=TOKEN, tokens_file=tokens, reviewer_token=TOKEN)
    first = bootstrap(
        factory, spec(), workspace_token=TOKEN, tokens_file=tokens, reviewer_token="r" * 48
    )
    assert (first.tenant_created, first.resources_created, first.integrations_created) == (
        True,
        2,
        1,
    )
    assert first.grant_written
    raw = tokens.read_text(encoding="utf-8")
    assert TOKEN not in raw
    assert stat.S_IMODE(tokens.stat().st_mode) == 0o640
    registry = TokenRegistry(TokenGrant.model_validate(g, strict=False) for g in json.loads(raw))
    principal = registry.authenticate(TOKEN)
    assert principal is not None and principal.tenant_id == spec().tenant_id
    reviewer = registry.authenticate("r" * 48)
    assert reviewer is not None and reviewer.subject == "revisor@lab"
    assert "r" * 48 not in raw

    again = bootstrap(factory, spec())
    assert (again.tenant_created, again.resources_created, again.integrations_created) == (
        False,
        0,
        0,
    )
    assert not again.grant_written
    with tenant_transaction(factory, spec().tenant_id) as session:
        resource = ResourceRepository(session, spec().tenant_id).get(
            spec().resources[0].resource_id
        )
    assert resource is not None and resource.external_id == "luma-lab-host"


def test_runtime_assembles_from_lab_config(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    _, factory, _ = database
    config = RuntimeConfig.load(LAB / "luma.json")
    environ: dict[str, Any] = {
        "LUMA_CONNECTOR_SECRET_ZABBIX_LAB": "k" * 64,
        "LUMA_CONNECTOR_SECRET_PG_LAB": "p" * 48,
    }
    runtime = build_runtime(
        config,
        factory,
        environ=environ,
        model=FakeModelClient([]),
        clock=lambda: datetime(2026, 12, 10, tzinfo=UTC),
    )
    assert runtime.tenant_ids == (UUID("5b0c7a1e-0000-4000-8000-00000000a001"),)
    assert runtime.investigator is not None


def test_readiness_probe_checks_the_database(
    database: tuple[Engine, sessionmaker[Session], str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from luma.api.app import _readiness_from_environment

    _, _, url = database
    monkeypatch.setenv("LUMA_DATABASE_URL", url)
    probe = _readiness_from_environment()
    assert probe is not None and probe() is True
    monkeypatch.setenv("LUMA_DATABASE_URL", "postgresql+psycopg://nobody:nothing@127.0.0.1:1/none")
    broken = _readiness_from_environment()
    assert broken is not None and broken() is False
    monkeypatch.delenv("LUMA_DATABASE_URL")
    assert _readiness_from_environment() is None

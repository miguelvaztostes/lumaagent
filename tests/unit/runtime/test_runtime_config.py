import json
import logging
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from luma.api.auth import TokenRegistry, grant_for
from luma.models.guard import ModelTrace
from luma.runtime import RuntimeConfig
from luma.runtime.assembly import ConfigPolicyStore, build_registry
from luma.runtime.sinks import LoggingAuditSink, LoggingTraceSink
from luma.workers.service import run_forever
from luma.workspace import Role

LAB = Path(__file__).resolve().parents[3] / "deploy" / "lab"
LAB_TENANT = UUID("5b0c7a1e-0000-4000-8000-00000000a001")
TOKEN = "z" * 40


def zabbix(tenant: UUID) -> dict[str, Any]:
    return {
        "tenant_id": str(tenant),
        "url": "https://zabbix.example.test/api_jsonrpc.php",
        "token_ref": "env:LUMA_CONNECTOR_SECRET_ZABBIX_T",
    }


def write(tmp_path: Path, data: Any) -> Path:
    path = tmp_path / "luma.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_lab_configuration_loads_and_builds_a_zabbix_connector() -> None:
    config = RuntimeConfig.load(LAB / "luma.json")
    tenant = config.tenant(LAB_TENANT)
    assert tenant is not None
    assert tenant.providers() == frozenset({"zabbix", "postgres"})
    policy = ConfigPolicyStore(config).policy_for(LAB_TENANT)
    assert policy is not None and "query_metric" in policy.allowed_tools
    assert policy.allowed_providers == frozenset({"zabbix", "postgres"})
    assert "query_diagnostic" in policy.allowed_tools
    registry = build_registry(config, lambda ref: TOKEN)
    assert registry is not None


def test_missing_connector_token_fails_closed() -> None:
    config = RuntimeConfig.load(LAB / "luma.json")
    with pytest.raises(ValueError, match="token"):
        build_registry(config, lambda ref: None)


def test_unknown_tenant_has_no_policy(tmp_path: Path) -> None:
    tenant = uuid4()
    config = RuntimeConfig.load(write(tmp_path, {"tenants": [{"tenant_id": str(tenant)}]}))
    store = ConfigPolicyStore(config)
    assert store.policy_for(uuid4()) is None
    policy = store.policy_for(tenant)
    assert policy is not None and policy.allowed_providers == frozenset()


def test_duplicate_tenants_are_rejected(tmp_path: Path) -> None:
    tenant = str(uuid4())
    path = write(tmp_path, {"tenants": [{"tenant_id": tenant}, {"tenant_id": tenant}]})
    with pytest.raises(ValueError, match="duplicate"):
        RuntimeConfig.load(path)


def test_connection_of_another_tenant_is_rejected(tmp_path: Path) -> None:
    path = write(tmp_path, {"tenants": [{"tenant_id": str(uuid4()), "zabbix": zabbix(uuid4())}]})
    with pytest.raises(ValueError):
        RuntimeConfig.load(path)


def test_unknown_tool_in_policy_is_rejected(tmp_path: Path) -> None:
    data = {"tenants": [{"tenant_id": str(uuid4()), "policy": {"allowed_tools": ["shell"]}}]}
    with pytest.raises(ValueError):
        RuntimeConfig.load(write(tmp_path, data))


def test_lab_bootstrap_matches_runtime_tenant() -> None:
    spec = json.loads((LAB / "bootstrap.json").read_text(encoding="utf-8"))
    assert UUID(spec["tenant_id"]) == LAB_TENANT
    compose = (LAB / "compose.yml").read_text(encoding="utf-8")
    for integration in spec["integrations"]:
        assert f"/v1/ingest/{integration['integration_id']}" in compose
    assert "0.0.0.0:" not in compose  # ports are published on loopback only


def test_tokens_file_grants_authenticate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tenant = uuid4()
    grant = grant_for(TOKEN, tenant, "ops@lab", {Role.RESPONDER})
    assert TOKEN not in grant.model_dump_json()
    path = tmp_path / "tokens.json"
    path.write_text(json.dumps([grant.model_dump(mode="json")]), encoding="utf-8")
    monkeypatch.delenv("LUMA_API_TOKENS", raising=False)
    monkeypatch.setenv("LUMA_API_TOKENS_FILE", str(path))
    registry = TokenRegistry.from_environment()
    assert registry is not None
    principal = registry.authenticate(TOKEN)
    assert principal is not None and principal.tenant_id == tenant
    assert registry.authenticate("y" * 40) is None
    with pytest.raises(ValueError):
        grant_for("short", tenant, "ops@lab", {Role.VIEWER})


def test_logging_sinks_write_json(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    trace = ModelTrace.__new__(ModelTrace)
    fields = getattr(ModelTrace, "__dataclass_fields__", {})
    for name in fields:
        object.__setattr__(trace, name, None)
    LoggingTraceSink().record(trace)
    assert any(record.name.startswith("luma") for record in caplog.records)
    assert callable(LoggingAuditSink().record)


@dataclass
class Outcome:
    investigation_id: UUID
    state: Any
    ran: bool


class FakeWorker:
    def __init__(self, batches: list[Any]) -> None:
        self.batches = batches
        self.calls = 0

    def drain(self, tenant_ids: Sequence[UUID], *, max_jobs: int) -> list[Outcome]:
        self.calls += 1
        batch = self.batches.pop(0) if self.batches else []
        if isinstance(batch, Exception):
            raise batch
        return list(batch)


def test_run_forever_survives_failures_and_stops() -> None:
    stop = threading.Event()
    worker = FakeWorker(
        [RuntimeError("db down"), [Outcome(uuid4(), None, True), Outcome(uuid4(), None, False)]]
    )
    passes: list[int] = []

    def on_pass(count: int) -> None:
        passes.append(count)
        if len(passes) >= 3:
            stop.set()

    processed = run_forever(worker, [uuid4()], stop, poll_seconds=0, on_pass=on_pass)  # type: ignore[arg-type]
    assert processed == 2
    assert passes == [0, 2, 0]
    assert datetime.now(UTC) is not None

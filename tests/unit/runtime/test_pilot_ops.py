import asyncio
import json
import logging
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import yaml
from httpx import ASGITransport, AsyncClient

from luma.api.app import create_app
from luma.runtime import RuntimeConfig, configure_logging
from luma.runtime.bootstrap import BootstrapSpec
from luma.runtime.logs import JsonFormatter, RedactingFilter, redact

PILOT = Path(__file__).resolve().parents[3] / "deploy" / "pilot"


def write(tmp_path: Path, tenants: list[dict[str, object]]) -> Path:
    path = tmp_path / "luma.json"
    path.write_text(json.dumps({"tenants": tenants}), encoding="utf-8")
    return path


def test_flags_default_to_shadow_and_can_pause_a_tenant(tmp_path: Path) -> None:
    active, paused, live = uuid4(), uuid4(), uuid4()
    config = RuntimeConfig.load(
        write(
            tmp_path,
            [
                {"tenant_id": str(active)},
                {"tenant_id": str(paused), "flags": {"investigate": False}},
                {"tenant_id": str(live), "flags": {"shadow": False}},
            ],
        )
    )
    assert config.investigating_tenants() == (active, live)
    assert config.is_shadow(active) and config.is_shadow(paused)
    assert not config.is_shadow(live)
    assert config.is_shadow(uuid4())  # unknown tenant fails closed


def test_pilot_examples_are_valid_and_start_in_shadow() -> None:
    config = RuntimeConfig.load(PILOT / "luma.example.json")
    (tenant,) = config.tenants
    assert tenant.flags.shadow is True
    assert tenant.zabbix is not None and tenant.zabbix.url.startswith("https://")
    assert not tenant.zabbix.allow_insecure_http
    spec = json.loads((PILOT / "bootstrap.example.json").read_text(encoding="utf-8"))
    assert BootstrapSpec.model_validate(spec, strict=False).tenant_id == tenant.tenant_id


def test_pilot_compose_is_hardened() -> None:
    compose = yaml.safe_load((PILOT / "compose.yml").read_text(encoding="utf-8"))
    for name in ("luma-api", "luma-worker", "luma-migrate", "luma-bootstrap"):
        service = compose["services"][name]
        assert service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert "no-new-privileges:true" in service["security_opt"]
        for port in service.get("ports", []):
            assert port.startswith("127.0.0.1:")
    assert "build" not in compose["services"]["luma-api"]  # pilot runs a pinned image


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("Authorization: Bearer abcdefghijkl123", "abcdefghijkl123"),
        ("token=supersecret123 ok", "supersecret123"),
        ("key sk-proj-abcdefghijklmnopqrstu", "sk-proj-abcdefghijklmnopqrstu"),
        ("postgresql+psycopg://luma_app:pw123456789@db:5432/luma", "pw123456789"),
        ('api_key: "xyz12345"', "xyz12345"),
    ],
)
def test_redaction_masks_secrets(raw: str, secret: str) -> None:
    assert secret not in redact(raw)


def test_redaction_keeps_operational_text() -> None:
    text = "investigation 1f2e state=completed cpu.util 95%"
    assert redact(text) == text


def test_json_formatter_and_filter_mask_messages_and_exceptions() -> None:
    record = logging.LogRecord(
        "luma.test", logging.ERROR, __file__, 1, "call failed token=%s", ("abcdef123456",), None
    )
    try:
        raise RuntimeError("header Bearer abcdefghijklmnop")
    except RuntimeError:
        import sys

        record.exc_info = sys.exc_info()
    assert RedactingFilter().filter(record)
    line = JsonFormatter().format(record)
    data = json.loads(line)
    assert data["level"] == "error" and data["logger"] == "luma.test"
    assert "abcdef123456" not in line and "abcdefghijklmnop" not in line


def test_configure_logging_is_idempotent_and_keeps_other_handlers() -> None:
    root = logging.getLogger()
    other = logging.NullHandler()
    root.addHandler(other)
    try:
        configure_logging({"LUMA_LOG_FORMAT": "json", "LUMA_LOG_LEVEL": "WARNING"})
        configure_logging({"LUMA_LOG_FORMAT": "text"})
        ours = [h for h in root.handlers if h.get_name() == "luma"]
        assert len(ours) == 1 and other in root.handlers
        assert logging.getLogger("httpx").level == logging.WARNING
    finally:
        root.removeHandler(other)
        for handler in [h for h in root.handlers if h.get_name() == "luma"]:
            root.removeHandler(handler)


def ready_status(probe: object) -> int:
    async def call() -> int:
        app = create_app(readiness=probe)  # type: ignore[arg-type]
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            return (await client.get("/ready")).status_code

    return asyncio.run(call())


def test_ready_reflects_dependency_probe() -> None:
    assert ready_status(lambda: True) == 200
    assert ready_status(lambda: False) == 503
    assert UUID(int=0) is not None

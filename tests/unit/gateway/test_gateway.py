import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from luma.gateway import (
    DEFAULT_CHECKS,
    CheckRequest,
    CheckResponse,
    CheckSpec,
    CheckStatus,
    DenyCode,
    GatewayAgent,
    GatewayClient,
    GatewayDenied,
    GatewayProtocolError,
    GatewayRegistration,
    InProcessTransport,
    open_sealed,
    seal,
)
from luma.gateway.checks import NoParams

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TENANT_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
KEY = b"k" * 32
ROOT = Path(__file__).parents[2] / "fixtures" / "linux_host"


def registration(**overrides: Any) -> GatewayRegistration:
    values: dict[str, Any] = {
        "tenant_id": TENANT_A,
        "gateway_id": "gw-a1",
        "targets": frozenset({"web-01", "web-02"}),
        "allowed_checks": frozenset(DEFAULT_CHECKS),
        "key_ref": "env:LUMA_GATEWAY_SECRET_A1",
        "host": "127.0.0.1",
    }
    values.update(overrides)
    return GatewayRegistration(**values)


class Registry:
    def __init__(self, *items: GatewayRegistration) -> None:
        self.items = {(r.tenant_id, r.gateway_id): r for r in items}

    def get(self, tenant_id: UUID, gateway_id: str) -> GatewayRegistration | None:
        return self.items.get((tenant_id, gateway_id))


class Recording(InProcessTransport):
    def __init__(self, agents: dict[str, GatewayAgent]) -> None:
        super().__init__(agents)
        self.sent: list[bytes] = []

    def send(self, registration: GatewayRegistration, data: bytes) -> bytes:
        self.sent.append(data)
        return super().send(registration, data)


def agent(**overrides: Any) -> GatewayAgent:
    values: dict[str, Any] = {
        "gateway_id": "gw-a1",
        "target": "web-01",
        "key": KEY,
        "host_root": ROOT,
        "clock": lambda: NOW,
    }
    values.update(overrides)
    return GatewayAgent(**values)


def client(
    gw: GatewayAgent | None = None, *, key: bytes = KEY, regs: Registry | None = None
) -> tuple[GatewayClient, Recording]:
    transport = Recording({"gw-a1": gw or agent()})
    return (
        GatewayClient(
            regs or Registry(registration()),
            lambda ref: key if ref == "env:LUMA_GATEWAY_SECRET_A1" else None,
            transport,
            clock=lambda: NOW,
        ),
        transport,
    )


def raw_request(**overrides: Any) -> bytes:
    values: dict[str, Any] = {
        "request_id": uuid4(),
        "tenant_id": TENANT_A,
        "gateway_id": "gw-a1",
        "target": "web-01",
        "check": "load_average",
        "check_version": 1,
        "issued_at": NOW,
        "expires_at": NOW + timedelta(seconds=30),
        "nonce": uuid4().hex,
    }
    values.update(overrides)
    return seal(CheckRequest.model_validate(values), KEY)


def decode(raw: bytes, key: bytes = KEY) -> CheckResponse:
    payload = open_sealed(raw, key)
    assert payload is not None
    return CheckResponse.model_validate(payload, strict=False)


# ---------------------------------------------------------------- approved checks


def test_load_memory_and_uptime_from_the_linux_fixture() -> None:
    gw, _ = client()
    load = gw.run(TENANT_A, "gw-a1", "web-01", "load_average")
    assert load.status is CheckStatus.OK
    assert load.output == {
        "load1": 3.42,
        "load5": 2.1,
        "load15": 1.05,
        "runnable": 4,
        "processes": 312,
    }
    memory = gw.run(TENANT_A, "gw-a1", "web-01", "memory_info").output
    assert memory["used_pct"] == 75.0 and memory["swap_free_kb"] == 1_500_000
    assert gw.run(TENANT_A, "gw-a1", "web-01", "uptime").output == {"uptime_seconds": 27510.33}


def test_top_processes_never_exposes_command_lines() -> None:
    gw, _ = client()
    by_cpu = gw.run(TENANT_A, "gw-a1", "web-01", "top_processes", {"limit": 2}).output
    assert [p["name"] for p in by_cpu["processes"]] == ["stress-ng", "java app"]
    assert by_cpu["scanned"] == 3
    by_mem = gw.run(TENANT_A, "gw-a1", "web-01", "top_processes", {"sort": "memory"}).output
    assert by_mem["processes"][0]["name"] == "java app"
    assert "hunter2" not in str(by_cpu) + str(by_mem)
    assert set(by_cpu["processes"][0]) == {"pid", "name", "cpu_ticks", "rss_kb"}


# ---------------------------------------------------------------- acceptance: replay and target


def test_replayed_request_is_denied() -> None:
    gw_agent = agent()
    gw, transport = client(gw_agent)
    assert gw.run(TENANT_A, "gw-a1", "web-01", "uptime").status is CheckStatus.OK
    replay = decode(gw_agent.handle(transport.sent[0]))
    assert replay.status is CheckStatus.DENIED and replay.deny_code is DenyCode.REPLAY


def test_wrong_target_is_denied_by_the_agent_and_unknown_target_by_the_server() -> None:
    gw, _ = client()
    other = gw.run(TENANT_A, "gw-a1", "web-02", "uptime")
    assert other.status is CheckStatus.DENIED and other.deny_code is DenyCode.WRONG_TARGET
    with pytest.raises(GatewayDenied):
        gw.run(TENANT_A, "gw-a1", "db-99", "uptime")
    with pytest.raises(GatewayDenied):
        gw.run(TENANT_B, "gw-a1", "web-01", "uptime")
    wrong_gateway = decode(agent().handle(raw_request(gateway_id="gw-zz")))
    assert wrong_gateway.deny_code is DenyCode.WRONG_GATEWAY


def test_no_free_shell_unknown_checks_and_extra_params_are_denied() -> None:
    gw, _ = client()
    with pytest.raises(GatewayDenied):
        gw.run(TENANT_A, "gw-a1", "web-01", "run_shell", {"cmd": "id"})
    shell = decode(agent().handle(raw_request(check="run_shell", params={"cmd": "id"})))
    assert shell.deny_code is DenyCode.UNKNOWN_CHECK
    extra = decode(agent().handle(raw_request(check="uptime", params={"cmd": "id"})))
    assert extra.deny_code is DenyCode.INVALID_PARAMS
    bad_limit = decode(agent().handle(raw_request(check="top_processes", params={"limit": 999})))
    assert bad_limit.deny_code is DenyCode.INVALID_PARAMS
    old = decode(agent().handle(raw_request(check_version=7)))
    assert old.deny_code is DenyCode.VERSION_MISMATCH


def test_check_must_be_allowed_for_the_tenant() -> None:
    regs = Registry(registration(allowed_checks=frozenset({"uptime"})))
    gw, _ = client(regs=regs)
    with pytest.raises(GatewayDenied):
        gw.run(TENANT_A, "gw-a1", "web-01", "top_processes")


@pytest.mark.parametrize(
    "overrides",
    [
        {"issued_at": NOW - timedelta(minutes=5), "expires_at": NOW - timedelta(minutes=4)},
        {
            "issued_at": NOW + timedelta(minutes=5),
            "expires_at": NOW + timedelta(minutes=5, seconds=10),
        },
        {"issued_at": NOW, "expires_at": NOW + timedelta(minutes=10)},
    ],
)
def test_expired_future_and_long_lived_requests_are_denied(overrides: dict[str, Any]) -> None:
    assert decode(agent().handle(raw_request(**overrides))).deny_code is DenyCode.EXPIRED


def test_forged_and_malformed_envelopes_are_denied() -> None:
    forged = seal(CheckRequest.model_validate_json(open_sealed_json(raw_request())), b"x" * 32)
    assert decode(agent().handle(forged)).deny_code is DenyCode.BAD_SIGNATURE
    for junk in (b"not json", b"[]", b'{"payload": 1, "signature": "x"}', b"x" * 20_000):
        assert decode(agent().handle(junk)).deny_code is DenyCode.BAD_SIGNATURE
    unsigned_shape = seal_payload({"check": "uptime"})
    assert decode(agent().handle(unsigned_shape)).deny_code is DenyCode.MALFORMED


def open_sealed_json(raw: bytes) -> str:
    import json

    payload = open_sealed(raw, KEY)
    return json.dumps(payload)


def seal_payload(payload: dict[str, Any]) -> bytes:
    from luma.gateway.protocol import canonical, sign

    return canonical({"payload": payload, "signature": sign(payload, KEY)})


def test_client_rejects_responses_it_cannot_verify_or_that_do_not_match() -> None:
    gw, _ = client(key=b"y" * 32)
    with pytest.raises(GatewayProtocolError):
        gw.run(TENANT_A, "gw-a1", "web-01", "uptime")

    impostor = agent(gateway_id="gw-other")
    gw, _ = client(impostor)
    assert gw.run(TENANT_A, "gw-a1", "web-01", "uptime").deny_code is DenyCode.WRONG_GATEWAY

    class Tampering(InProcessTransport):
        def send(self, registration: GatewayRegistration, data: bytes) -> bytes:
            response = decode(super().send(registration, data))
            return seal(response.model_copy(update={"request_id": uuid4()}), KEY)

    tampered = GatewayClient(
        Registry(registration()),
        lambda _: KEY,
        Tampering({"gw-a1": agent()}),
        clock=lambda: NOW,
    )
    with pytest.raises(GatewayProtocolError):
        tampered.run(TENANT_A, "gw-a1", "web-01", "uptime")

    missing_key = GatewayClient(
        Registry(registration()), lambda _: None, InProcessTransport({}), clock=lambda: NOW
    )
    with pytest.raises(GatewayDenied):
        missing_key.run(TENANT_A, "gw-a1", "web-01", "uptime")
    unreachable = GatewayClient(
        Registry(registration()), lambda _: KEY, InProcessTransport({}), clock=lambda: NOW
    )
    with pytest.raises(GatewayProtocolError):
        unreachable.run(TENANT_A, "gw-a1", "web-01", "uptime")


# ---------------------------------------------------------------- limits


def test_rate_limit() -> None:
    gw, _ = client(agent(max_requests_per_minute=2))
    statuses = [gw.run(TENANT_A, "gw-a1", "web-01", "uptime").deny_code for _ in range(3)]
    assert statuses == [None, None, DenyCode.RATE_LIMITED]


def slow(*_: Any) -> dict[str, Any]:
    time.sleep(1)
    return {}


def boom(*_: Any) -> dict[str, Any]:
    raise RuntimeError("/etc/shadow unreadable")


def huge(*_: Any) -> dict[str, Any]:
    return {"items": ["x" * 100 for _ in range(500)], "note": "ok"}


def test_timeout_error_and_output_limits() -> None:
    checks = {
        "uptime": CheckSpec("uptime", 1, NoParams, slow, timeout_seconds=0.05),
        "load_average": CheckSpec("load_average", 1, NoParams, boom),
        "memory_info": CheckSpec("memory_info", 1, NoParams, huge),
    }
    gw, _ = client(agent(checks=checks))
    assert gw.run(TENANT_A, "gw-a1", "web-01", "uptime").status is CheckStatus.TIMEOUT
    failed = gw.run(TENANT_A, "gw-a1", "web-01", "load_average")
    assert failed.status is CheckStatus.ERROR and "shadow" not in str(failed)
    big = gw.run(TENANT_A, "gw-a1", "web-01", "memory_info")
    assert big.truncated and big.output["note"] == "ok"
    assert 0 < len(big.output["items"]) < 500


def test_reader_does_not_follow_links_out_of_the_root(tmp_path: Path) -> None:
    (tmp_path / "proc").mkdir()
    secret = tmp_path.parent / f"secret-{uuid4().hex}"
    secret.write_text("top secret")
    (tmp_path / "proc" / "loadavg").symlink_to(secret)
    gw, _ = client(agent(host_root=tmp_path))
    result = gw.run(TENANT_A, "gw-a1", "web-01", "load_average")
    assert result.status is CheckStatus.ERROR
    secret.unlink()


def test_agent_requires_a_strong_key() -> None:
    with pytest.raises(ValueError):
        agent(key=b"short")

from importlib import import_module

from luma.main import app


def test_agent_boundaries_are_explicit_packages() -> None:
    boundaries = {
        "actions",
        "api",
        "audit",
        "automation",
        "business",
        "connectors",
        "delivery",
        "discovery",
        "domain",
        "evidence",
        "gateway",
        "ingestion",
        "knowledge",
        "mcp",
        "models",
        "modes",
        "observability",
        "orchestration",
        "policies",
        "persistence",
        "postmortem",
        "slo",
        "telemetry",
        "tools",
        "workers",
    }

    for boundary in boundaries:
        assert import_module(f"luma.{boundary}") is not None


def test_asgi_entrypoint_exposes_luma() -> None:
    assert app.title == "Luma"


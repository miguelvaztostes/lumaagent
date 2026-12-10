import json
import re
from typing import Any

import yaml

from luma.modes import ArtifactKind, find_secrets, validate_content
from luma.observability import Thresholds, generate

SERVICE_MAP: dict[str, Any] = {
    "repository": "loja",
    "services": [
        {
            "name": "api",
            "kind": "app",
            "root": "api",
            "language": "python",
            "frameworks": ["fastapi"],
            "datastores": ["postgresql", "redis"],
            "queues": [],
            "signals": {"metrics": True, "tracing": False, "logs": False, "health": True},
            "routes": 4,
        },
        {
            "name": "web",
            "kind": "app",
            "root": "web",
            "language": "javascript",
            "frameworks": ["express"],
            "datastores": [],
            "queues": ["kafka"],
            "signals": {"metrics": False, "tracing": True, "logs": False, "health": False},
            "routes": 2,
        },
        {"name": "db", "kind": "datastore", "root": None, "datastores": ["postgresql"]},
        {"name": "grafana", "kind": "third_party", "root": None},
    ],
    "gaps": ["nenhuma regra de alerta versionada"],
}


def by_name() -> dict[str, str]:
    return {f.name: f.content for f in generate(SERVICE_MAP, Thresholds(0.02, 0.5, 5))}


def test_every_generated_file_passes_artifact_validation() -> None:
    files = generate(SERVICE_MAP)
    assert {f.name for f in files} == {
        "observability/instrumentation-plan.md",
        "observability/otel-collector.yaml",
        "observability/alerts/symptoms.rules.yaml",
        "observability/dashboards/api.json",
        "observability/dashboards/web.json",
    }
    for item in files:
        validate_content(ArtifactKind(item.kind), item.content)
        assert find_secrets(item.content) == []


def test_plan_is_grounded_in_the_map() -> None:
    plan = by_name()["observability/instrumentation-plan.md"]
    assert "opentelemetry-distro" in plan and "@opentelemetry/sdk-node" in plan
    assert "ativar tracing" in plan.split("## web")[0]  # api lacks tracing
    assert "expor `/health`" in plan.split("## web")[1]  # web lacks health
    assert "postgres_exporter" in plan and "kafka_exporter" in plan
    assert "grafana" not in plan.split("## Bancos")[0]  # third party is not instrumented
    assert "nenhuma regra de alerta versionada" in plan


def test_collector_pipelines_reference_defined_components_and_env_only() -> None:
    raw = by_name()["observability/otel-collector.yaml"]
    config = yaml.safe_load(raw)
    for pipeline in config["service"]["pipelines"].values():
        assert set(pipeline["receivers"]) <= set(config["receivers"])
        assert set(pipeline["processors"]) <= set(config["processors"])
        assert set(pipeline["exporters"]) <= set(config["exporters"])
    for exporter in config["exporters"].values():
        assert exporter["endpoint"].startswith("${env:")
    assert not re.search(r"https?://", raw)


def test_alert_rules_are_well_formed_and_use_thresholds() -> None:
    rules = yaml.safe_load(by_name()["observability/alerts/symptoms.rules.yaml"])
    assert [g["name"] for g in rules["groups"]] == ["luma-api-symptoms", "luma-web-symptoms"]
    for group in rules["groups"]:
        for rule in group["rules"]:
            assert rule["expr"].count("(") == rule["expr"].count(")")
            assert rule["expr"].count("{") == rule["expr"].count("}")
            assert rule["labels"]["severity"] in {"page", "ticket"}
            assert rule["annotations"]["runbook_url"].startswith("runbooks/")
    api = rules["groups"][0]["rules"]
    assert "> 0.02" in api[0]["expr"] and api[0]["for"] == "5m"
    assert "> 0.5" in api[1]["expr"]
    assert 'service_name="api"' in api[0]["expr"]


def test_dashboards_have_four_golden_signals() -> None:
    dashboard = json.loads(by_name()["observability/dashboards/api.json"])
    assert len(dashboard["panels"]) == 4
    assert all('service_name="api"' in p["targets"][0]["expr"] for p in dashboard["panels"])


def test_map_without_code_services_still_gets_plan_and_collector() -> None:
    files = generate({"repository": "x", "services": [{"name": "db", "kind": "datastore"}]})
    assert [f.kind for f in files] == ["instrumentation_plan", "otel_collector_config"]

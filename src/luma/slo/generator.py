"""SLO mode artifacts: SLO specs per journey, recording rules, burn-rate alerts, budget policy.

Journeys come from an approved journey map. SLIs use the OpenTelemetry HTTP server metric as
exported to Prometheus, filtered by the journey's route templates (``http_route``).
"""

import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import yaml

from luma.slo.math import DEFAULT_WINDOWS, allowed_bad_minutes, error_budget

DURATION = "http_server_request_duration_seconds"
WINDOW_LABELS = {
    timedelta(minutes=5): "5m",
    timedelta(minutes=30): "30m",
    timedelta(hours=1): "1h",
    timedelta(hours=6): "6h",
    timedelta(days=3): "3d",
}


@dataclass(frozen=True)
class SloTargets:
    availability: float = 0.995
    latency: float = 0.99
    latency_threshold_seconds: float = 0.5
    window_days: int = 30

    def __post_init__(self) -> None:
        for value in (self.availability, self.latency):
            error_budget(value)
        if not 0 < self.latency_threshold_seconds <= 60 or not 7 <= self.window_days <= 90:
            raise ValueError("latency threshold must be in (0, 60] s and window 7 to 90 days")


@dataclass(frozen=True)
class SloFile:
    kind: str
    name: str
    content: str


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "journey"


def _routes(journey: dict[str, Any]) -> list[str]:
    routes = [str(r) for r in journey.get("routes", [])]
    routes += [str(step.get("route")) for step in journey.get("steps", []) if step.get("route")]
    return sorted(set(routes))


def _selector(journey: dict[str, Any]) -> str:
    routes = _routes(journey)
    pattern = "|".join(re.escape(r).replace("\\", "\\\\") for r in routes) or ".*"
    services = sorted(
        {str(s) for s in journey.get("services", [])}
        | {str(step["service"]) for step in journey.get("steps", []) if step.get("service")}
    )
    service = "|".join(re.escape(s) for s in services) or ".*"
    return f'service_name=~"{service}",http_route=~"{pattern}"'


def _journeys(journey_map: dict[str, Any]) -> list[dict[str, Any]]:
    return [j for j in journey_map.get("journeys", []) if isinstance(j, dict) and _routes(j)]


def slo_specs(journey_map: dict[str, Any], targets: SloTargets) -> str:
    window = timedelta(days=targets.window_days)
    documents = []
    for journey in _journeys(journey_map):
        slug = _slug(journey["name"])
        documents.append(
            {
                "slo": f"{slug}-availability",
                "journey": journey["name"],
                "status": "proposto; revisar com o dono da jornada",
                "sli": {
                    "type": "availability",
                    "good": "respostas HTTP sem status 5xx",
                    "valid": "todas as requisicoes das rotas da jornada",
                    "routes": _routes(journey),
                },
                "objective": targets.availability,
                "window": f"{targets.window_days}d",
                "error_budget": {
                    "ratio": round(error_budget(targets.availability), 6),
                    "minutes_if_fully_down": round(
                        allowed_bad_minutes(targets.availability, window), 1
                    ),
                },
                "owner": None,
            }
        )
        documents.append(
            {
                "slo": f"{slug}-latency",
                "journey": journey["name"],
                "status": "proposto; revisar com o dono da jornada",
                "sli": {
                    "type": "latency",
                    "good": f"requisicoes abaixo de {targets.latency_threshold_seconds:g}s",
                    "valid": "todas as requisicoes das rotas da jornada",
                    "routes": _routes(journey),
                },
                "objective": targets.latency,
                "window": f"{targets.window_days}d",
                "owner": None,
            }
        )
    return yaml.safe_dump_all(documents, sort_keys=False, allow_unicode=True) if documents else ""


def recording_rules(journey_map: dict[str, Any], targets: SloTargets) -> str:
    groups = []
    spans = sorted({w.long for w in DEFAULT_WINDOWS} | {w.short for w in DEFAULT_WINDOWS})
    for journey in _journeys(journey_map):
        slug = _slug(journey["name"]).replace("-", "_")
        selector = _selector(journey)
        rules = []
        for span in spans:
            label = WINDOW_LABELS[span]
            rules.append(
                {
                    "record": f"journey:{slug}:availability_error_ratio:rate{label}",
                    "expr": (
                        f'sum(rate({DURATION}_count{{{selector},http_response_status_code=~"5.."}}[{label}]))'
                        f" / sum(rate({DURATION}_count{{{selector}}}[{label}]))"
                    ),
                }
            )
            rules.append(
                {
                    "record": f"journey:{slug}:latency_error_ratio:rate{label}",
                    "expr": (
                        f"1 - (sum(rate({DURATION}_bucket{{{selector},"
                        f'le="{targets.latency_threshold_seconds:g}"}}[{label}]))'
                        f" / sum(rate({DURATION}_count{{{selector}}}[{label}])))"
                    ),
                }
            )
        groups.append({"name": f"luma-slo-{_slug(journey['name'])}-recording", "rules": rules})
    return yaml.safe_dump({"groups": groups}, sort_keys=False)


def burn_rate_alerts(journey_map: dict[str, Any], targets: SloTargets) -> str:
    groups = []
    for journey in _journeys(journey_map):
        slug = _slug(journey["name"]).replace("-", "_")
        rules = []
        for sli, objective in (
            ("availability", targets.availability),
            ("latency", targets.latency),
        ):
            budget = error_budget(objective)
            for window in DEFAULT_WINDOWS:
                long_label, short_label = WINDOW_LABELS[window.long], WINDOW_LABELS[window.short]
                threshold = round(window.factor * budget, 8)
                rules.append(
                    {
                        "alert": f"{_slug(journey['name'])}-{sli}-burn-{long_label}",
                        "expr": (
                            f"journey:{slug}:{sli}_error_ratio:rate{long_label} > {threshold}"
                            f" and journey:{slug}:{sli}_error_ratio:rate{short_label} > {threshold}"
                        ),
                        "labels": {
                            "severity": window.severity,
                            "journey": journey["name"],
                            "sli": sli,
                        },
                        "annotations": {
                            "summary": (
                                f"{journey['name']}: {sli} queimando o orcamento "
                                f"{window.factor:g}x "
                                f"({window.budget_consumed:.0%} do orcamento em {long_label})"
                            ),
                            "runbook_url": f"runbooks/slo-{_slug(journey['name'])}.md",
                        },
                    }
                )
        groups.append({"name": f"luma-slo-{_slug(journey['name'])}-burn", "rules": rules})
    return yaml.safe_dump({"groups": groups}, sort_keys=False, allow_unicode=True)


def budget_policy(journey_map: dict[str, Any], targets: SloTargets) -> str:
    policy = {
        "policy": "error-budget",
        "window": f"{targets.window_days}d",
        "journeys": [j["name"] for j in _journeys(journey_map)],
        "rules": [
            {"when": "orcamento restante > 50%", "then": "entregas normais"},
            {
                "when": "orcamento restante entre 0% e 50%",
                "then": "priorizar confiabilidade no planejamento; mudancas de risco com canary",
            },
            {
                "when": "orcamento esgotado",
                "then": (
                    "congelar mudancas nao urgentes ate recuperar; postmortem obrigatorio"
                    " se um unico incidente consumiu mais de 20%"
                ),
            },
        ],
        "alerting": [
            {
                "severity": w.severity,
                "burn_rate": w.factor,
                "long_window": WINDOW_LABELS[w.long],
                "short_window": WINDOW_LABELS[w.short],
                "budget_consumed": round(w.budget_consumed, 4),
            }
            for w in DEFAULT_WINDOWS
        ],
        "review": "mensal, com o dono de cada jornada",
        "status": "proposta; precisa de aprovacao do time e do produto",
    }
    return yaml.safe_dump(policy, sort_keys=False, allow_unicode=True)


def generate(journey_map: dict[str, Any], targets: SloTargets | None = None) -> list[SloFile]:
    chosen = targets or SloTargets()
    if not _journeys(journey_map):
        return []
    return [
        SloFile("slo_spec", "slo/slos.yaml", slo_specs(journey_map, chosen)),
        SloFile(
            "prometheus_rules", "slo/recording.rules.yaml", recording_rules(journey_map, chosen)
        ),
        SloFile(
            "prometheus_rules", "slo/burn-rate.rules.yaml", burn_rate_alerts(journey_map, chosen)
        ),
        SloFile("alert_policy", "slo/error-budget-policy.yaml", budget_policy(journey_map, chosen)),
    ]

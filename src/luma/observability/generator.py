"""Technical observability mode: from an approved service map to reviewable artifacts.

Deterministic templates, no model: every recommendation is derived from the service map facts
(language, frameworks, datastores, existing signals). Metric names follow the OpenTelemetry
HTTP semantic conventions as exported to Prometheus. Endpoints and credentials are always
``${env:...}`` references; nothing is applied anywhere.
"""

import json
from dataclasses import dataclass
from typing import Any

import yaml

OTEL_PACKAGES = {
    "python": [
        "opentelemetry-distro",
        "opentelemetry-exporter-otlp",
        "opentelemetry-instrumentation (auto: opentelemetry-bootstrap -a install)",
    ],
    "javascript": [
        "@opentelemetry/sdk-node",
        "@opentelemetry/auto-instrumentations-node",
        "@opentelemetry/exporter-trace-otlp-http",
        "@opentelemetry/exporter-metrics-otlp-http",
    ],
    "go": [
        "go.opentelemetry.io/otel",
        "go.opentelemetry.io/otel/sdk",
        "go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp",
        "go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracegrpc",
    ],
    "java": ["opentelemetry-javaagent.jar (-javaagent, zero code)"],
    "kotlin": ["opentelemetry-javaagent.jar (-javaagent, zero code)"],
    "ruby": [
        "opentelemetry-sdk",
        "opentelemetry-instrumentation-all",
        "opentelemetry-exporter-otlp",
    ],
    "php": ["open-telemetry/sdk", "open-telemetry/exporter-otlp"],
}
DURATION = "http_server_request_duration_seconds"
USE_BY_DATASTORE = {
    "postgresql": ("postgres_exporter", "pg_stat_activity_count", "pg_up"),
    "mysql": ("mysqld_exporter", "mysql_global_status_threads_connected", "mysql_up"),
    "redis": ("redis_exporter", "redis_connected_clients", "redis_up"),
    "mongodb": ("mongodb_exporter", "mongodb_connections", "mongodb_up"),
    "rabbitmq": (
        "rabbitmq prometheus plugin",
        "rabbitmq_queue_messages_ready",
        "rabbitmq_identity_info",
    ),
    "kafka": ("kafka_exporter", "kafka_consumergroup_lag", "kafka_brokers"),
}


@dataclass(frozen=True)
class Thresholds:
    error_ratio: float = 0.05
    latency_p95_seconds: float = 1.0
    for_minutes: int = 10


@dataclass(frozen=True)
class GeneratedFile:
    kind: str
    name: str
    content: str


def _code_services(service_map: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        s
        for s in service_map.get("services", [])
        if isinstance(s, dict) and s.get("kind") == "app" and s.get("root") is not None
    ]


def _datastores(service_map: dict[str, Any]) -> list[str]:
    found: set[str] = set()
    for service in service_map.get("services", []):
        if isinstance(service, dict):
            found.update(str(d) for d in service.get("datastores", []))
            found.update(str(q) for q in service.get("queues", []))
    return sorted(found)


def _slug(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in name.lower()).strip("-")[:60]


def instrumentation_plan(service_map: dict[str, Any], thresholds: Thresholds) -> str:
    lines = [
        f"# Plano de instrumentacao: {service_map.get('repository', 'repositorio')}",
        "",
        "Gerado a partir do mapa de servicos aprovado. Revise antes de aplicar.",
        "",
        "## Padroes para todos os servicos",
        "",
        "- OpenTelemetry com exportacao OTLP para o collector (`OTEL_EXPORTER_OTLP_ENDPOINT`).",
        "- `service.name`, `service.version` e `deployment.environment` como atributos de recurso.",
        "- Logs em JSON com `trace_id` e `span_id` para correlacao;"
        " sem dados pessoais nem segredos.",
        "- Quatro sinais de ouro por servico HTTP: latencia, trafego, erros e saturacao.",
        f"- Alerta por sintoma: erro > {thresholds.error_ratio:.0%} ou p95 > "
        f"{thresholds.latency_p95_seconds:g}s por {thresholds.for_minutes} min.",
        "",
    ]
    for service in _code_services(service_map):
        signals = service.get("signals", {})
        language = service.get("language") or "desconhecida"
        frameworks = ", ".join(service.get("frameworks", [])) or "nenhum identificado"
        present = ", ".join(k for k, v in signals.items() if v) or "nenhum sinal identificado"
        lines += [
            f"## {service['name']}",
            "",
            f"- Linguagem: {language}; frameworks: {frameworks}.",
            f"- Ja tem: {present}.",
        ]
        packages = OTEL_PACKAGES.get(language)
        if packages:
            lines.append("- Pacotes OpenTelemetry: " + "; ".join(f"`{p}`" for p in packages) + ".")
        else:
            lines.append("- Linguagem sem receita pronta: confirmar SDK OpenTelemetry com o time.")
        todo = []
        if not signals.get("tracing"):
            todo.append("ativar tracing com propagacao W3C (`traceparent`)")
        if not signals.get("metrics"):
            todo.append(f"exportar metricas HTTP (`{DURATION}` histograma)")
        if not signals.get("logs"):
            todo.append("trocar logs de texto por JSON estruturado")
        if not signals.get("health") and service.get("routes"):
            todo.append("expor `/health` (liveness) e `/ready` (dependencias)")
        lines.append(
            "- Fazer: " + ("; ".join(todo) if todo else "nada pendente identificado") + "."
        )
        lines.append("")
    stores = _datastores(service_map)
    if stores:
        lines += ["## Bancos e filas (metodo USE)", ""]
        for store in stores:
            exporter = USE_BY_DATASTORE.get(store)
            if exporter:
                lines.append(
                    f"- {store}: `{exporter[0]}`; saturacao em `{exporter[1]}`,"
                    f" disponibilidade em `{exporter[2]}`."
                )
            else:
                lines.append(f"- {store}: confirmar exporter com o time.")
        lines.append("")
    gaps = service_map.get("gaps", [])
    if gaps:
        lines += ["## Lacunas herdadas da descoberta", ""] + [f"- {g}" for g in gaps] + [""]
    return "\n".join(lines)


def collector_config(service_map: dict[str, Any]) -> str:
    config = {
        "receivers": {
            "otlp": {
                "protocols": {
                    "grpc": {"endpoint": "0.0.0.0:4317"},
                    "http": {"endpoint": "0.0.0.0:4318"},
                }
            },
        },
        "processors": {
            "memory_limiter": {
                "check_interval": "1s",
                "limit_percentage": 80,
                "spike_limit_percentage": 20,
            },
            "resource": {
                "attributes": [
                    {
                        "key": "deployment.environment",
                        "value": "${env:DEPLOYMENT_ENVIRONMENT}",
                        "action": "upsert",
                    }
                ]
            },
            "batch": {},
        },
        "exporters": {
            "prometheusremotewrite": {"endpoint": "${env:PROMETHEUS_REMOTE_WRITE_URL}"},
            "otlp/traces": {"endpoint": "${env:TRACES_OTLP_ENDPOINT}"},
            "otlphttp/logs": {"endpoint": "${env:LOGS_OTLP_ENDPOINT}"},
        },
        "extensions": {"health_check": {}},
        "service": {
            "extensions": ["health_check"],
            "pipelines": {
                "metrics": {
                    "receivers": ["otlp"],
                    "processors": ["memory_limiter", "resource", "batch"],
                    "exporters": ["prometheusremotewrite"],
                },
                "traces": {
                    "receivers": ["otlp"],
                    "processors": ["memory_limiter", "resource", "batch"],
                    "exporters": ["otlp/traces"],
                },
                "logs": {
                    "receivers": ["otlp"],
                    "processors": ["memory_limiter", "resource", "batch"],
                    "exporters": ["otlphttp/logs"],
                },
            },
        },
    }
    header = (
        f"# OpenTelemetry Collector para {service_map.get('repository', 'repositorio')}\n"
        "# Endpoints vem de variaveis de ambiente; nada de credencial neste arquivo.\n"
    )
    return header + yaml.safe_dump(config, sort_keys=False)


def _p95(selector: str) -> str:
    return f"histogram_quantile(0.95, sum by (le) (rate({DURATION}_bucket{{{selector}}}[5m])))"


def prometheus_rules(service_map: dict[str, Any], thresholds: Thresholds) -> str:
    groups = []
    for service in _code_services(service_map):
        name = service["name"]
        selector = f'service_name="{name}"'
        rules = [
            {
                "alert": f"{_slug(name)}-high-error-ratio",
                "expr": (
                    f'sum(rate({DURATION}_count{{{selector},http_response_status_code=~"5.."}}[5m]))'
                    f" / sum(rate({DURATION}_count{{{selector}}}[5m])) > {thresholds.error_ratio}"
                ),
                "for": f"{thresholds.for_minutes}m",
                "labels": {"severity": "page", "service": name},
                "annotations": {
                    "summary": f"{name}: taxa de erro acima de {thresholds.error_ratio:.0%}",
                    "runbook_url": f"runbooks/{_slug(name)}-errors.md",
                },
            },
            {
                "alert": f"{_slug(name)}-high-latency-p95",
                "expr": f"{_p95(selector)} > {thresholds.latency_p95_seconds}",
                "for": f"{thresholds.for_minutes}m",
                "labels": {"severity": "ticket", "service": name},
                "annotations": {
                    "summary": f"{name}: p95 acima de {thresholds.latency_p95_seconds:g}s",
                    "runbook_url": f"runbooks/{_slug(name)}-latency.md",
                },
            },
            {
                "alert": f"{_slug(name)}-no-traffic",
                "expr": f"sum(rate({DURATION}_count{{{selector}}}[15m])) == 0",
                "for": "15m",
                "labels": {"severity": "ticket", "service": name},
                "annotations": {
                    "summary": f"{name}: sem trafego por 15 minutos",
                    "runbook_url": f"runbooks/{_slug(name)}-traffic.md",
                },
            },
        ]
        groups.append({"name": f"luma-{_slug(name)}-symptoms", "rules": rules})
    return yaml.safe_dump({"groups": groups}, sort_keys=False)


def grafana_dashboard(service: dict[str, Any]) -> str:
    name = service["name"]
    selector = f'service_name="{name}"'

    def panel(pid: int, title: str, expr: str, unit: str, x: int, y: int) -> dict[str, Any]:
        return {
            "id": pid,
            "type": "timeseries",
            "title": title,
            "datasource": {"type": "prometheus", "uid": "${datasource}"},
            "gridPos": {"h": 8, "w": 12, "x": x, "y": y},
            "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
            "targets": [{"refId": "A", "expr": expr}],
        }

    dashboard = {
        "title": f"{name}: sinais de ouro",
        "uid": f"luma-{_slug(name)}"[:40],
        "tags": ["luma", "golden-signals"],
        "schemaVersion": 39,
        "time": {"from": "now-6h", "to": "now"},
        "templating": {
            "list": [{"name": "datasource", "type": "datasource", "query": "prometheus"}]
        },
        "panels": [
            panel(
                1,
                "Trafego (req/s)",
                f"sum(rate({DURATION}_count{{{selector}}}[5m]))",
                "reqps",
                0,
                0,
            ),
            panel(
                2,
                "Erros (%)",
                f'sum(rate({DURATION}_count{{{selector},http_response_status_code=~"5.."}}[5m]))'
                f" / sum(rate({DURATION}_count{{{selector}}}[5m]))",
                "percentunit",
                12,
                0,
            ),
            panel(
                3,
                "Latencia p95 (s)",
                _p95(selector),
                "s",
                0,
                8,
            ),
            panel(
                4,
                "Saturacao (CPU do processo)",
                f"sum(rate(process_cpu_time_seconds_total{{{selector}}}[5m]))",
                "percentunit",
                12,
                8,
            ),
        ],
    }
    return json.dumps(dashboard, indent=2, ensure_ascii=False)


def generate(
    service_map: dict[str, Any], thresholds: Thresholds | None = None
) -> list[GeneratedFile]:
    limits = thresholds or Thresholds()
    files = [
        GeneratedFile(
            "instrumentation_plan",
            "observability/instrumentation-plan.md",
            instrumentation_plan(service_map, limits),
        ),
        GeneratedFile(
            "otel_collector_config",
            "observability/otel-collector.yaml",
            collector_config(service_map),
        ),
    ]
    if _code_services(service_map):
        files.append(
            GeneratedFile(
                "prometheus_rules",
                "observability/alerts/symptoms.rules.yaml",
                prometheus_rules(service_map, limits),
            )
        )
        for service in _code_services(service_map):
            files.append(
                GeneratedFile(
                    "grafana_dashboard",
                    f"observability/dashboards/{_slug(service['name'])}.json",
                    grafana_dashboard(service),
                )
            )
    return files

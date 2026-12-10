"""Business observability: KPIs per journey, tied to technical signals and SLOs.

For every journey in an approved journey map the Luma proposes:

* **proxy** KPIs that work today from the OpenTelemetry HTTP metric (no code change);
* **business** KPIs that need a small counter in the code, with the exact metric name,
  allowed attributes and where to increment it;
* the SLOs of the same journey, when an approved SLO spec is given.

Business metrics never carry personal data or unbounded labels: no user, e-mail, document,
order id or per-customer value. Alert hints compare with the same hour last week and are
tickets, not pages, until the team validates them.
"""

import json
from dataclasses import dataclass
from typing import Any

import yaml

from luma.slo.generator import DURATION
from luma.slo.generator import _journeys as journeys_with_routes
from luma.slo.generator import _routes as journey_routes
from luma.slo.generator import _selector as journey_selector
from luma.slo.generator import _slug as slug

FORBIDDEN_ATTRIBUTES = (
    "user_id",
    "email",
    "cpf",
    "cnpj",
    "phone",
    "order_id",
    "session_id",
    "ip",
    "card",
    "amount_per_customer",
)


@dataclass(frozen=True, slots=True)
class Counter:
    metric: str
    question: str
    attributes: dict[str, tuple[str, ...]]
    where: str
    ratio: tuple[str, str] | None = None  # (attribute, good value) for a success-rate KPI


@dataclass(frozen=True, slots=True)
class BusinessFile:
    kind: str
    name: str
    content: str


CATALOG: tuple[tuple[tuple[str, ...], tuple[Counter, ...]], ...] = (
    (
        ("login", "sessao"),
        (
            Counter(
                "business_login_attempts_total",
                "Quantas pessoas conseguem entrar?",
                {"outcome": ("success", "invalid_credentials", "locked", "error")},
                "no handler de login, depois de validar a credencial",
                ("outcome", "success"),
            ),
        ),
    ),
    (
        ("cadastro",),
        (
            Counter(
                "business_signups_total",
                "Quantos cadastros sao concluidos?",
                {"outcome": ("completed", "rejected", "error")},
                "quando o cadastro e confirmado",
                ("outcome", "completed"),
            ),
        ),
    ),
    (
        ("compra", "pagamento"),
        (
            Counter(
                "business_checkouts_started_total",
                "Quantas compras comecam?",
                {},
                "quando o checkout e aberto",
            ),
            Counter(
                "business_orders_total",
                "Quantos pedidos sao fechados?",
                {"status": ("placed", "failed")},
                "quando o pedido e gravado",
                ("status", "placed"),
            ),
            Counter(
                "business_payments_total",
                "Quantos pagamentos sao aprovados?",
                {
                    "method": ("card", "pix", "boleto", "other"),
                    "outcome": ("approved", "declined", "error"),
                },
                "na resposta do provedor de pagamento",
                ("outcome", "approved"),
            ),
            Counter(
                "business_order_value_total",
                "Quanto foi vendido (soma, sem valor por cliente)?",
                {"currency": ("BRL", "USD", "other")},
                "junto com business_orders_total placed, somando o valor do pedido",
            ),
        ),
    ),
    (
        ("busca", "catalogo"),
        (
            Counter(
                "business_searches_total",
                "As buscas encontram algo?",
                {"has_results": ("true", "false")},
                "depois de executar a busca",
                ("has_results", "true"),
            ),
        ),
    ),
    (
        ("arquivo", "envio"),
        (
            Counter(
                "business_uploads_total",
                "Os envios de arquivo terminam?",
                {"outcome": ("stored", "rejected", "error")},
                "quando o arquivo e armazenado ou recusado",
                ("outcome", "stored"),
            ),
        ),
    ),
    (
        ("notifica",),
        (
            Counter(
                "business_notifications_total",
                "As notificacoes sao entregues?",
                {
                    "channel": ("email", "sms", "push", "webhook"),
                    "outcome": ("delivered", "failed"),
                },
                "na confirmacao do provedor de envio",
                ("outcome", "delivered"),
            ),
        ),
    ),
)


def counters_for(name: str) -> tuple[Counter, ...]:
    lowered = name.lower()
    for words, counters in CATALOG:
        if any(word in lowered for word in words):
            return counters
    metric = f"business_{slug(name).replace('-', '_')}_total"
    return (
        Counter(
            metric,
            f"A jornada '{name}' conclui com sucesso?",
            {"outcome": ("success", "failure")},
            "no ponto em que a jornada termina",
            ("outcome", "success"),
        ),
    )


def _rate(metric: str, matcher: str = "", window: str = "5m") -> str:
    selector = f"{{{matcher}}}" if matcher else ""
    return f"sum(rate({metric}{selector}[{window}]))"


def _kpis(counter: Counter) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = [
        {
            "kpi": counter.metric.removesuffix("_total"),
            "type": "business",
            "question": counter.question,
            "expr": _rate(counter.metric, window="1h") + " * 3600",
            "unit": "por hora",
            "alert_hint": {
                "severity": "ticket",
                "expr": (
                    f"{_rate(counter.metric, window='30m')} < 0.5 * "
                    f"sum(rate({counter.metric}[30m] offset 1w))"
                ),
                "note": (
                    "queda de mais de 50% contra a mesma hora da semana passada; "
                    "validar antes de virar pagina"
                ),
            },
        }
    ]
    if counter.ratio:
        attribute, good = counter.ratio
        items.append(
            {
                "kpi": f"{counter.metric.removesuffix('_total')}_success_ratio",
                "type": "business",
                "question": f"{counter.question} (taxa)",
                "expr": (
                    f"{_rate(counter.metric, f'{attribute}="{good}"', '1h')} / "
                    f"{_rate(counter.metric, window='1h')}"
                ),
                "unit": "razao",
            }
        )
    return items


def _linked_slos(slo_spec: str | None) -> dict[str, list[str]]:
    linked: dict[str, list[str]] = {}
    if not slo_spec:
        return linked
    for document in yaml.safe_load_all(slo_spec):
        if isinstance(document, dict) and document.get("journey") and document.get("slo"):
            linked.setdefault(str(document["journey"]), []).append(str(document["slo"]))
    return linked


def business_kpis(journey_map: dict[str, Any], slo_spec: str | None = None) -> str:
    linked = _linked_slos(slo_spec)
    journeys = []
    for journey in journeys_with_routes(journey_map):
        name = str(journey["name"])
        selector = journey_selector(journey)
        counters = counters_for(name)
        proxies = [
            {
                "kpi": f"{slug(name).replace('-', '_')}_requests_per_hour",
                "type": "proxy",
                "question": "Quanto a jornada e usada (pelas rotas HTTP)?",
                "expr": f"sum(rate({DURATION}_count{{{selector}}}[1h])) * 3600",
                "unit": "requisicoes por hora",
            },
            {
                "kpi": f"{slug(name).replace('-', '_')}_http_success_ratio",
                "type": "proxy",
                "question": "Que parte das chamadas termina sem erro (2xx e 3xx)?",
                "expr": (
                    f'sum(rate({DURATION}_count{{{selector},http_response_status_code=~"[23].."}}[1h]))'
                    f" / sum(rate({DURATION}_count{{{selector}}}[1h]))"
                ),
                "unit": "razao",
                "caveat": "4xx de regra de negocio (senha errada, cartao recusado) derruba o proxy",
            },
        ]
        journeys.append(
            {
                "journey": name,
                "owner": None,
                "routes": journey_routes(journey),
                "slos": linked.get(name, []),
                "kpis": proxies + [kpi for counter in counters for kpi in _kpis(counter)],
                "instrumentation": [
                    {
                        "metric": counter.metric,
                        "type": "counter (OpenTelemetry)",
                        "where": counter.where,
                        "attributes": {k: list(v) for k, v in counter.attributes.items()},
                    }
                    for counter in counters
                ],
            }
        )
    if not journeys:
        return ""
    document = {
        "status": "proposto; confirmar KPIs, metas e donos com o negocio",
        "rules": {
            "forbidden_attributes": list(FORBIDDEN_ATTRIBUTES),
            "attribute_values": "somente os valores listados; qualquer outro vira 'other'",
            "alerts": "alert_hint e sugestao de ticket; nenhuma pagina sem validacao do time",
        },
        "journeys": journeys,
    }
    return yaml.safe_dump(document, sort_keys=False, allow_unicode=True)


def dashboard(kpis_yaml: str) -> str:
    document = yaml.safe_load(kpis_yaml)
    panels: list[dict[str, Any]] = []
    y = 0
    for index, journey in enumerate(document["journeys"]):
        panels.append(
            {
                "id": len(panels) + 1,
                "type": "row",
                "title": journey["journey"],
                "gridPos": {"h": 1, "w": 24, "x": 0, "y": y},
                "collapsed": index > 2,
                "panels": [],
            }
        )
        y += 1
        for position, kpi in enumerate(journey["kpis"]):
            ratio = kpi["unit"] == "razao"
            panels.append(
                {
                    "id": len(panels) + 1,
                    "type": "stat" if ratio else "timeseries",
                    "title": f"{kpi['question']} [{kpi['type']}]",
                    "datasource": {"type": "prometheus", "uid": "${datasource}"},
                    "gridPos": {
                        "h": 6,
                        "w": 8,
                        "x": (position % 3) * 8,
                        "y": y + (position // 3) * 6,
                    },
                    "fieldConfig": {
                        "defaults": {"unit": "percentunit" if ratio else "short"},
                        "overrides": [],
                    },
                    "targets": [{"refId": "A", "expr": kpi["expr"]}],
                }
            )
        y += 6 * ((len(journey["kpis"]) + 2) // 3)
    board = {
        "title": "Jornadas: visao de negocio",
        "uid": "luma-business",
        "tags": ["luma", "business"],
        "schemaVersion": 39,
        "time": {"from": "now-7d", "to": "now"},
        "templating": {
            "list": [{"name": "datasource", "type": "datasource", "query": "prometheus"}]
        },
        "panels": panels,
    }
    return json.dumps(board, indent=2, ensure_ascii=False)


def generate(journey_map: dict[str, Any], slo_spec: str | None = None) -> list[BusinessFile]:
    kpis = business_kpis(journey_map, slo_spec)
    if not kpis:
        return []
    return [
        BusinessFile("business_kpis", "business/kpis.yaml", kpis),
        BusinessFile("grafana_dashboard", "business/dashboard.json", dashboard(kpis)),
    ]

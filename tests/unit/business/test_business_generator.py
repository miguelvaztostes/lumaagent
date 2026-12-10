import json

import yaml

from luma.business import FORBIDDEN_ATTRIBUTES, counters_for, generate

JOURNEYS = {
    "journeys": [
        {"name": "Compra e pagamento", "services": ["api"], "routes": ["/checkout", "/pay"]},
        {"name": "Login e sessao", "services": ["api"], "routes": ["/login"]},
        {"name": "Relatorios", "services": ["web"], "routes": ["/reports/{id}"]},
        {"name": "Sem rotas", "services": ["api"], "routes": []},
    ]
}
SLOS = yaml.safe_dump_all(
    [
        {"slo": "compra-e-pagamento-availability", "journey": "Compra e pagamento"},
        {"slo": "compra-e-pagamento-latency", "journey": "Compra e pagamento"},
        {"note": "ignored"},
    ]
)


def test_kpis_cover_journeys_with_routes_and_link_slos() -> None:
    files = generate(JOURNEYS, SLOS)
    assert [(f.kind, f.name) for f in files] == [
        ("business_kpis", "business/kpis.yaml"),
        ("grafana_dashboard", "business/dashboard.json"),
    ]
    doc = yaml.safe_load(files[0].content)
    names = [j["journey"] for j in doc["journeys"]]
    assert names == ["Compra e pagamento", "Login e sessao", "Relatorios"]
    compra = doc["journeys"][0]
    assert compra["slos"] == ["compra-e-pagamento-availability", "compra-e-pagamento-latency"]
    assert doc["journeys"][1]["slos"] == []
    metrics = {i["metric"] for i in compra["instrumentation"]}
    assert "business_payments_total" in metrics and "business_orders_total" in metrics
    kinds = {k["type"] for k in compra["kpis"]}
    assert kinds == {"proxy", "business"}
    ratio = next(k for k in compra["kpis"] if k["kpi"] == "business_payments_success_ratio")
    assert 'outcome="approved"' in ratio["expr"]
    hint = next(k for k in compra["kpis"] if "alert_hint" in k)["alert_hint"]
    assert hint["severity"] == "ticket" and "offset 1w" in hint["expr"]


def test_no_personal_or_unbounded_attributes() -> None:
    doc = yaml.safe_load(generate(JOURNEYS)[0].content)
    for journey in doc["journeys"]:
        for item in journey["instrumentation"]:
            assert not set(item["attributes"]) & set(FORBIDDEN_ATTRIBUTES)
            assert all(isinstance(v, list) and len(v) <= 5 for v in item["attributes"].values())


def test_unknown_journey_gets_generic_counter_and_dashboard_is_valid() -> None:
    (counter,) = counters_for("Relatorios mensais")
    assert counter.metric == "business_relatorios_mensais_total"
    board = json.loads(generate(JOURNEYS)[1].content)
    rows = [p for p in board["panels"] if p["type"] == "row"]
    assert [r["title"] for r in rows] == ["Compra e pagamento", "Login e sessao", "Relatorios"]
    assert len({p["id"] for p in board["panels"]}) == len(board["panels"])
    assert all(p["targets"][0]["expr"] for p in board["panels"] if p["type"] != "row")


def test_nothing_without_routes() -> None:
    assert generate({"journeys": [{"name": "x", "routes": []}]}) == []

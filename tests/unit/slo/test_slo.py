import math
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import yaml

from luma.modes import ArtifactKind, find_secrets, validate_content
from luma.slo import (
    DEFAULT_WINDOWS,
    Sample,
    SloTargets,
    allowed_bad_minutes,
    backtest,
    burn_rate,
    error_budget,
    generate,
)

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def test_budget_arithmetic_matches_the_workbook() -> None:
    assert math.isclose(error_budget(0.999), 0.001)
    assert math.isclose(allowed_bad_minutes(0.999, timedelta(days=30)), 43.2)
    assert burn_rate(good=990, total=1000, target=0.999) == pytest.approx(10.0)
    assert burn_rate(good=0, total=0, target=0.999) is None  # no data is not zero
    assert [round(w.budget_consumed, 3) for w in DEFAULT_WINDOWS] == [0.02, 0.05, 0.1]
    with pytest.raises(ValueError):
        error_budget(1.0)


def minutes(
    count: int, bad_from: int = -1, bad_to: int = -1, bad_ratio: float = 0.0
) -> list[Sample]:
    samples = []
    for minute in range(count):
        total = 100.0
        bad = total * bad_ratio if bad_from <= minute < bad_to else 0.0
        samples.append(Sample(T0 + timedelta(minutes=minute), total - bad, total))
    return samples


def test_backtest_pages_fast_for_a_hard_outage_and_stays_quiet_on_noise() -> None:
    outage = backtest(minutes(6 * 60, bad_from=120, bad_to=150, bad_ratio=0.5), target=0.999)
    assert outage.first_page is not None
    assert outage.first_page - (T0 + timedelta(minutes=120)) <= timedelta(minutes=5)
    assert outage.budget_remaining is not None and outage.budget_remaining < 0
    assert {f.factor for f in outage.firings} >= {14.4}

    noise = backtest(minutes(6 * 60, bad_from=0, bad_to=6 * 60, bad_ratio=0.0005), target=0.999)
    assert noise.firings == () and noise.first_page is None
    assert noise.sli == pytest.approx(0.9995)
    assert noise.budget_remaining == pytest.approx(0.5)


def test_backtest_reports_gaps_and_rejects_bad_samples() -> None:
    samples = [*minutes(10), Sample(T0 + timedelta(minutes=10), 0, 0)]
    result = backtest(samples, target=0.99)
    assert result.samples_without_data == 1 and result.sli == 1.0
    assert backtest([Sample(T0, 0, 0)], target=0.99).sli is None
    with pytest.raises(ValueError):
        backtest([Sample(T0, 5, 3)], target=0.99)


JOURNEY_MAP: dict[str, Any] = {
    "repository": "loja",
    "journeys": [
        {
            "name": "Compra e pagamento",
            "services": ["api", "web"],
            "routes": ["/checkout", "/payments/{id}"],
        },
        {
            "name": "Login",
            "steps": [{"route": "/auth/login", "service": "api", "purpose": "entra"}],
        },
        {"name": "Sem rotas", "routes": []},
    ],
}


def test_generated_slo_artifacts_are_valid_and_grounded() -> None:
    files = generate(JOURNEY_MAP, SloTargets(availability=0.999, latency=0.99))
    assert [f.name for f in files] == [
        "slo/slos.yaml",
        "slo/recording.rules.yaml",
        "slo/burn-rate.rules.yaml",
        "slo/error-budget-policy.yaml",
    ]
    for item in files:
        validate_content(ArtifactKind(item.kind), item.content)
        assert find_secrets(item.content) == []
    slos = list(yaml.safe_load_all(files[0].content))
    assert [s["slo"] for s in slos] == [
        "compra-e-pagamento-availability",
        "compra-e-pagamento-latency",
        "login-availability",
        "login-latency",
    ]
    assert slos[0]["error_budget"]["minutes_if_fully_down"] == 43.2
    recording = yaml.safe_load(files[1].content)["groups"][0]["rules"]
    assert any(r["record"].endswith("rate1h") for r in recording)
    assert 'http_route=~"/checkout|/payments/\\\\{id\\\\}"' in recording[0]["expr"]
    burn = yaml.safe_load(files[2].content)["groups"][0]["rules"]
    page = next(r for r in burn if r["alert"] == "compra-e-pagamento-availability-burn-1h")
    assert "> 0.0144" in page["expr"] and " and " in page["expr"]
    assert page["labels"]["severity"] == "page"
    for rule in burn:
        assert rule["expr"].count("(") == rule["expr"].count(")")


def test_no_journey_with_routes_means_no_files_and_bad_targets_fail() -> None:
    assert generate({"journeys": [{"name": "x", "routes": []}]}) == []
    with pytest.raises(ValueError):
        SloTargets(availability=1.0)
    with pytest.raises(ValueError):
        SloTargets(window_days=400)

from typing import Any
from uuid import uuid4

import pytest

from luma.actions import ACTIONS, PlanSpec, SimulatedExecutor, plan_hash, validate
from luma.actions.catalog import UnknownAction


def test_catalog_validates_params_and_refuses_unknown_actions() -> None:
    spec, clean = validate(
        "scale_deployment", {"namespace": "loja", "deployment": "api", "replicas": "3"}
    )
    assert spec.risk.value == "medium" and clean == {
        "namespace": "loja",
        "deployment": "api",
        "replicas": 3,
    }
    _, files = validate("clear_old_files", {"path": "/srv/app/logs/"})
    assert files == {"path": "/srv/app/logs", "pattern": "*.log", "older_than_days": 7}
    with pytest.raises(UnknownAction):
        validate("run_shell", {"cmd": "reboot"})
    for bad in (
        ("restart_service", {"service": "nginx; reboot"}),
        ("scale_deployment", {"namespace": "loja", "deployment": "api", "replicas": 500}),
        ("clear_old_files", {"path": "/etc"}),
        ("toggle_feature_flag", {"flag": "x", "enabled": True, "extra": 1}),
    ):
        with pytest.raises(ValueError, match="invalid params"):
            validate(*bad)
    assert ACTIONS["rollback_deployment"].risk.value == "high"


def test_hash_changes_with_any_field() -> None:
    tenant, plan, resource = uuid4(), uuid4(), uuid4()
    base = plan_hash(tenant, plan, resource, "restart_service", {"service": "nginx"})
    assert base == plan_hash(tenant, plan, resource, "restart_service", {"service": "nginx"})
    assert base != plan_hash(tenant, plan, resource, "restart_service", {"service": "apache"})
    assert base != plan_hash(uuid4(), plan, resource, "restart_service", {"service": "nginx"})
    assert len(base) == 64


def test_simulated_executor_describes_and_can_fail() -> None:
    executor = SimulatedExecutor(
        fail_execute={"rollback_deployment"}, fail_verify={"restart_service"}
    )
    plans: dict[str, dict[str, Any]] = {
        "restart_service": {"service": "nginx"},
        "scale_deployment": {"namespace": "a", "deployment": "b", "replicas": 2},
        "rollback_deployment": {"namespace": "a", "deployment": "b"},
        "clear_old_files": {"path": "/srv/x", "pattern": "*.log", "older_than_days": 3},
        "toggle_feature_flag": {"flag": "checkout_v2", "enabled": False},
    }
    for action, params in plans.items():
        spec = PlanSpec(uuid4(), uuid4(), "web-01", "test", action, params)
        dry = executor.dry_run(spec)
        assert dry["simulated"] and dry["changes_system"] is False and dry["would"]
        if action == "rollback_deployment":
            with pytest.raises(RuntimeError):
                executor.execute(spec)
        else:
            assert executor.execute(spec)["simulated"]
        assert executor.verify(spec)["ok"] is (action != "restart_service")
    assert (
        "desligar"
        in executor.dry_run(
            PlanSpec(
                uuid4(), uuid4(), "w", "t", "toggle_feature_flag", plans["toggle_feature_flag"]
            )
        )["would"][0]
    )
    assert executor.dry_run(PlanSpec(uuid4(), uuid4(), "w", "t", "other", {}))["would"] == [
        "acao other"
    ]

"""Executors. Only a simulated executor exists: it never touches any host or API.

A real executor must be added in its own task, behind a new ADR, per-tenant credentials
with least privilege and the same approval flow.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class PlanSpec:
    plan_id: UUID
    tenant_id: UUID
    resource_name: str
    environment: str
    action: str
    params: dict[str, Any]


class Executor(Protocol):
    name: str

    def dry_run(self, plan: PlanSpec) -> dict[str, Any]: ...

    def execute(self, plan: PlanSpec) -> dict[str, Any]: ...

    def verify(self, plan: PlanSpec) -> dict[str, Any]: ...


def _describe(plan: PlanSpec) -> list[str]:
    p = plan.params
    target = f"{plan.resource_name} ({plan.environment})"
    match plan.action:
        case "restart_service":
            return [
                f"systemctl restart {p['service']} em {target}",
                f"conferir {p['service']} ativo",
            ]
        case "scale_deployment":
            return [
                f"registrar replicas atuais de {p['namespace']}/{p['deployment']}",
                f"escalar para {p['replicas']} replicas",
                "esperar rollout ficar pronto",
            ]
        case "rollback_deployment":
            return [
                f"registrar revisao atual de {p['namespace']}/{p['deployment']}",
                "voltar para a revisao anterior",
                "esperar rollout ficar pronto",
            ]
        case "clear_old_files":
            return [
                f"listar {p['pattern']} com mais de {p['older_than_days']} dias em {p['path']}",
                "apagar os arquivos listados",
            ]
        case "toggle_feature_flag":
            state = "ligar" if p["enabled"] else "desligar"
            return [f"{state} a flag {p['flag']}"]
    return [f"acao {plan.action}"]


@dataclass
class SimulatedExecutor:
    """Deterministic stand-in used in CI, the lab and the pilot."""

    fail_execute: set[str] = field(default_factory=set)
    fail_verify: set[str] = field(default_factory=set)
    name: str = "simulated"

    def dry_run(self, plan: PlanSpec) -> dict[str, Any]:
        return {"simulated": True, "would": _describe(plan), "changes_system": False}

    def execute(self, plan: PlanSpec) -> dict[str, Any]:
        if plan.action in self.fail_execute:
            raise RuntimeError("simulated execution failure")
        return {"simulated": True, "did": _describe(plan)}

    def verify(self, plan: PlanSpec) -> dict[str, Any]:
        ok = plan.action not in self.fail_verify
        return {"simulated": True, "ok": ok, "checked": _describe(plan)[-1]}

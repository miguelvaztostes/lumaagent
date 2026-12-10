"""Closed catalog of remediation actions.

The model may only *propose* one of these, with parameters validated here. Nothing outside
this catalog can ever be planned, approved or executed.
"""

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID

from pydantic import Field, ValidationError

from luma.automation.procedure import CleanOldFiles
from luma.domain.base import DomainModel

CATALOG_VERSION = 1
Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.@-]{1,64}$")]
K8sName = Annotated[str, Field(pattern=r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")]


class Risk(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class RestartService(DomainModel):
    service: Name


class ScaleDeployment(DomainModel):
    namespace: K8sName
    deployment: K8sName
    replicas: Annotated[int, Field(ge=1, le=50)]


class RollbackDeployment(DomainModel):
    namespace: K8sName
    deployment: K8sName


class ToggleFeatureFlag(DomainModel):
    flag: Name
    enabled: bool


@dataclass(frozen=True, slots=True)
class ActionSpec:
    name: str
    title: str
    params: type[DomainModel]
    risk: Risk
    undo: str


ACTIONS: dict[str, ActionSpec] = {
    spec.name: spec
    for spec in (
        ActionSpec(
            "restart_service",
            "Reiniciar servico",
            RestartService,
            Risk.MEDIUM,
            "Nao ha desfazer; verificar saude e escalar se piorar",
        ),
        ActionSpec(
            "scale_deployment",
            "Mudar replicas de um deployment",
            ScaleDeployment,
            Risk.MEDIUM,
            "Voltar ao numero de replicas registrado no dry-run",
        ),
        ActionSpec(
            "rollback_deployment",
            "Voltar deployment para a versao anterior",
            RollbackDeployment,
            Risk.HIGH,
            "Reaplicar a versao registrada no dry-run",
        ),
        ActionSpec(
            "clear_old_files",
            "Apagar arquivos antigos de um diretorio de aplicacao",
            CleanOldFiles,
            Risk.MEDIUM,
            "Nao ha desfazer; os arquivos apagados nao voltam",
        ),
        ActionSpec(
            "toggle_feature_flag",
            "Ligar ou desligar uma feature flag",
            ToggleFeatureFlag,
            Risk.LOW,
            "Inverter a flag de novo",
        ),
    )
}


class UnknownAction(ValueError):
    pass


def validate(action: str, params: dict[str, Any]) -> tuple[ActionSpec, dict[str, Any]]:
    spec = ACTIONS.get(action)
    if spec is None:
        raise UnknownAction(f"action {action!r} is not in the catalog")
    try:
        model = spec.params.model_validate(params, strict=False)
    except ValidationError as error:
        raise ValueError(f"invalid params for {action}: {error.error_count()} error(s)") from None
    clean = model.model_dump(mode="json", exclude={"kind"})
    return spec, clean


def plan_hash(
    tenant_id: UUID, plan_id: UUID, resource_id: UUID, action: str, params: dict[str, Any]
) -> str:
    """What the approver sees is exactly what runs: any change gives a new hash."""
    canonical = json.dumps(
        {
            "catalog": CATALOG_VERSION,
            "tenant": str(tenant_id),
            "plan": str(plan_id),
            "resource": str(resource_id),
            "action": action,
            "params": params,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()

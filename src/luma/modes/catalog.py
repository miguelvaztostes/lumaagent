"""The modes of the single Luma agent, the artifacts each may produce and the maturity trail.

Every mode shares the same core (tenant, connectors, evidence, model, reviewer, workspace).
Modes outside diagnosis only *propose*: they produce versioned artifacts for human review and
never apply anything themselves.
"""

from dataclasses import dataclass
from enum import StrEnum


class Mode(StrEnum):
    DIAGNOSIS = "diagnosis"
    DISCOVERY = "discovery"
    OBSERVABILITY = "observability"
    BUSINESS_OBSERVABILITY = "business_observability"
    SLO = "slo"
    POSTMORTEM = "postmortem"
    AUTOMATION = "automation"
    CICD = "cicd"
    IAC = "iac"
    READINESS = "readiness"


class ArtifactKind(StrEnum):
    SERVICE_MAP = "service_map"
    JOURNEY_MAP = "journey_map"
    INSTRUMENTATION_PLAN = "instrumentation_plan"
    OTEL_COLLECTOR_CONFIG = "otel_collector_config"
    PROMETHEUS_RULES = "prometheus_rules"
    ZABBIX_TEMPLATE = "zabbix_template"
    GRAFANA_DASHBOARD = "grafana_dashboard"
    BUSINESS_KPIS = "business_kpis"
    SLO_SPEC = "slo_spec"
    ALERT_POLICY = "alert_policy"
    POSTMORTEM = "postmortem"
    STATUS_UPDATE = "status_update"
    TOIL_INVENTORY = "toil_inventory"
    RUNBOOK = "runbook"
    ANSIBLE_PLAYBOOK = "ansible_playbook"
    PIPELINE = "pipeline"
    PIPELINE_REVIEW = "pipeline_review"
    TERRAFORM = "terraform"
    IAC_REVIEW = "iac_review"
    READINESS_REVIEW = "readiness_review"
    ACTION_PLAN = "action_plan"


class MediaType(StrEnum):
    MARKDOWN = "text/markdown"
    YAML = "application/yaml"
    JSON = "application/json"
    HCL = "text/x-hcl"


@dataclass(frozen=True, slots=True)
class ModeSpec:
    mode: Mode
    title: str
    goal: str
    artifacts: frozenset[ArtifactKind]
    writes_outside: bool = False  # only the action controller may ever set this, behind approval


def _spec(mode: Mode, title: str, goal: str, *kinds: ArtifactKind) -> ModeSpec:
    return ModeSpec(mode, title, goal, frozenset(kinds))


CATALOG: dict[Mode, ModeSpec] = {
    spec.mode: spec
    for spec in (
        _spec(
            Mode.DIAGNOSIS,
            "Diagnostico",
            "Investigar alertas com evidencia e hipoteses revisadas.",
            ArtifactKind.ACTION_PLAN,
        ),
        _spec(
            Mode.DISCOVERY,
            "Descoberta",
            "Mapear servicos, dependencias e jornadas criticas a partir do que existe.",
            ArtifactKind.SERVICE_MAP,
            ArtifactKind.JOURNEY_MAP,
        ),
        _spec(
            Mode.OBSERVABILITY,
            "Observabilidade tecnica",
            "Planejar instrumentacao, coleta, paineis e alertas por sintoma.",
            ArtifactKind.INSTRUMENTATION_PLAN,
            ArtifactKind.OTEL_COLLECTOR_CONFIG,
            ArtifactKind.PROMETHEUS_RULES,
            ArtifactKind.ZABBIX_TEMPLATE,
            ArtifactKind.GRAFANA_DASHBOARD,
        ),
        _spec(
            Mode.BUSINESS_OBSERVABILITY,
            "Observabilidade de negocio",
            "Ligar KPIs de cada jornada aos sinais tecnicos e aos SLOs.",
            ArtifactKind.BUSINESS_KPIS,
            ArtifactKind.GRAFANA_DASHBOARD,
        ),
        _spec(
            Mode.SLO,
            "SLO e disponibilidade",
            "Definir SLIs, SLOs, error budget e alertas por burn rate.",
            ArtifactKind.SLO_SPEC,
            ArtifactKind.ALERT_POLICY,
            ArtifactKind.PROMETHEUS_RULES,
        ),
        _spec(
            Mode.POSTMORTEM,
            "Postmortem",
            "Rascunhar postmortem sem culpa e comunicados a partir da investigacao.",
            ArtifactKind.POSTMORTEM,
            ArtifactKind.STATUS_UPDATE,
        ),
        _spec(
            Mode.AUTOMATION,
            "Automacao e toil",
            "Medir toil e propor automacao: runbook, depois playbook.",
            ArtifactKind.TOIL_INVENTORY,
            ArtifactKind.RUNBOOK,
            ArtifactKind.ANSIBLE_PLAYBOOK,
        ),
        _spec(
            Mode.CICD,
            "CI/CD",
            "Revisar e propor pipelines com gates, canary e rollback.",
            ArtifactKind.PIPELINE,
            ArtifactKind.PIPELINE_REVIEW,
        ),
        _spec(
            Mode.IAC,
            "Infraestrutura como codigo",
            "Revisar e propor Terraform e Ansible com checagens de seguranca.",
            ArtifactKind.TERRAFORM,
            ArtifactKind.ANSIBLE_PLAYBOOK,
            ArtifactKind.IAC_REVIEW,
        ),
        _spec(
            Mode.READINESS,
            "Prontidao",
            "Avaliar prontidao de producao (PRR) e o nivel de maturidade do servico.",
            ArtifactKind.READINESS_REVIEW,
        ),
    )
}

MEDIA_TYPES: dict[ArtifactKind, MediaType] = {
    **{kind: MediaType.MARKDOWN for kind in ArtifactKind},
    ArtifactKind.SERVICE_MAP: MediaType.JSON,
    ArtifactKind.JOURNEY_MAP: MediaType.JSON,
    ArtifactKind.OTEL_COLLECTOR_CONFIG: MediaType.YAML,
    ArtifactKind.PROMETHEUS_RULES: MediaType.YAML,
    ArtifactKind.ZABBIX_TEMPLATE: MediaType.YAML,
    ArtifactKind.GRAFANA_DASHBOARD: MediaType.JSON,
    ArtifactKind.BUSINESS_KPIS: MediaType.YAML,
    ArtifactKind.SLO_SPEC: MediaType.YAML,
    ArtifactKind.ALERT_POLICY: MediaType.YAML,
    ArtifactKind.ANSIBLE_PLAYBOOK: MediaType.YAML,
    ArtifactKind.PIPELINE: MediaType.YAML,
    ArtifactKind.TERRAFORM: MediaType.HCL,
    ArtifactKind.ACTION_PLAN: MediaType.JSON,
}


class Stage(StrEnum):
    INVENTORY = "inventory"
    JOURNEYS = "journeys"
    INSTRUMENTATION = "instrumentation"
    COLLECTION = "collection"
    SLO = "slo"
    ALERTING = "alerting"
    RUNBOOKS = "runbooks"
    POSTMORTEM = "postmortem"
    AUTOMATION = "automation"
    DELIVERY = "delivery"


@dataclass(frozen=True, slots=True)
class StageSpec:
    stage: Stage
    order: int
    title: str
    done_when: str
    mode: Mode


TRAIL: tuple[StageSpec, ...] = (
    StageSpec(
        Stage.INVENTORY,
        1,
        "Inventario",
        "Cada servico tem dono, criticidade e onde roda.",
        Mode.DISCOVERY,
    ),
    StageSpec(
        Stage.JOURNEYS,
        2,
        "Jornadas criticas",
        "As tres jornadas principais estao mapeadas com seus servicos.",
        Mode.DISCOVERY,
    ),
    StageSpec(
        Stage.INSTRUMENTATION,
        3,
        "Instrumentacao",
        "Cada servico critico emite os quatro sinais de ouro.",
        Mode.OBSERVABILITY,
    ),
    StageSpec(
        Stage.COLLECTION,
        4,
        "Coleta e paineis",
        "Cada jornada tem um painel.",
        Mode.OBSERVABILITY,
    ),
    StageSpec(
        Stage.SLO,
        5,
        "SLIs e SLOs",
        "O SLO tem dono e foi revisado.",
        Mode.SLO,
    ),
    StageSpec(
        Stage.ALERTING,
        6,
        "Alertas",
        "Todo alerta que acorda alguem tem runbook.",
        Mode.SLO,
    ),
    StageSpec(
        Stage.RUNBOOKS,
        7,
        "Runbooks e diagnostico",
        "Os alertas criticos tem investigacao automatica.",
        Mode.DIAGNOSIS,
    ),
    StageSpec(
        Stage.POSTMORTEM,
        8,
        "Postmortem",
        "Todo incidente grave gera postmortem com acoes rastreadas.",
        Mode.POSTMORTEM,
    ),
    StageSpec(
        Stage.AUTOMATION,
        9,
        "Automacao e toil",
        "O toil esta medido e tem meta.",
        Mode.AUTOMATION,
    ),
    StageSpec(
        Stage.DELIVERY,
        10,
        "Entrega segura",
        "Nenhum deploy e manual; ha gates, canary e rollback.",
        Mode.CICD,
    ),
)
STAGES: dict[Stage, StageSpec] = {spec.stage: spec for spec in TRAIL}


def mode_allows(mode: Mode, kind: ArtifactKind) -> bool:
    return kind in CATALOG[mode].artifacts

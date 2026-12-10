"""GitHub Actions delivery pipeline proposed from an approved service map.

Order: test, build an immutable image per service, deploy to staging with smoke tests,
then a production canary behind a protected environment (human approval), an SLO check,
promotion and automatic rollback on failure. Deploy commands are calls to scripts the team
owns (``deploy/*.sh``); the Luma cannot know the target platform and never deploys.
"""

import re
from typing import Any

import yaml

SETUP: dict[str, list[dict[str, Any]]] = {
    "python": [
        {"uses": "actions/setup-python@v5", "with": {"python-version": "3.12"}},
        {"run": "pip install -e '.[dev]' || pip install -r requirements.txt pytest"},
    ],
    "javascript": [
        {"uses": "actions/setup-node@v4", "with": {"node-version": "22"}},
        {"run": "npm ci"},
    ],
    "go": [{"uses": "actions/setup-go@v5", "with": {"go-version": "stable"}}],
    "java": [
        {"uses": "actions/setup-java@v4", "with": {"distribution": "temurin", "java-version": "21"}}
    ],
    "kotlin": [
        {"uses": "actions/setup-java@v4", "with": {"distribution": "temurin", "java-version": "21"}}
    ],
    "ruby": [{"uses": "ruby/setup-ruby@v1", "with": {"bundler-cache": True}}],
    "php": [
        {"uses": "shivammathur/setup-php@v2", "with": {"php-version": "8.3"}},
        {"run": "composer install"},
    ],
    "rust": [],
}
TEST = {
    "python": "pytest",
    "javascript": "npm test",
    "go": "go test ./...",
    "java": "mvn -B verify",
    "kotlin": "./gradlew check",
    "ruby": "bundle exec rspec",
    "php": "vendor/bin/phpunit",
    "rust": "cargo test",
}
CHECKOUT = {"uses": "actions/checkout@v4", "with": {"persist-credentials": False}}


def _job_id(name: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-")[:40] or "service"


def _services(service_map: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        s
        for s in service_map.get("services", [])
        if isinstance(s, dict) and s.get("kind") == "app" and s.get("root") is not None
    ]


def generate(service_map: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
    services = _services(service_map)
    if not services:
        return "", ()
    gaps = [
        "Fixar cada action pelo SHA do commit (as tags sao so o ponto de partida)",
        "Escrever deploy/deploy.sh, smoke.sh, check-slo.sh, promote.sh e rollback.sh "
        "para a plataforma do time",
        "Criar os environments staging e production com revisores obrigatorios no GitHub",
    ]
    jobs: dict[str, Any] = {}
    builds: list[str] = []
    for service in services:
        sid = _job_id(str(service["name"]))
        root = str(service["root"]) or "."
        language = str(service.get("language") or "")
        if language in TEST:
            jobs[f"test-{sid}"] = {
                "runs-on": "ubuntu-latest",
                "timeout-minutes": 20,
                "defaults": {"run": {"working-directory": root}},
                "steps": [CHECKOUT, *SETUP[language], {"run": TEST[language]}],
            }
        else:
            gaps.append(
                f"Linguagem de `{service['name']}` desconhecida: definir o comando de teste"
            )
        needs = [f"test-{sid}"] if language in TEST else []
        jobs[f"build-{sid}"] = {
            "runs-on": "ubuntu-latest",
            "needs": needs or None,
            "if": "github.event_name == 'push'",
            "permissions": {"contents": "read", "packages": "write"},
            "outputs": {"image": "${{ steps.push.outputs.image }}"},
            "steps": [
                CHECKOUT,
                {
                    "name": "Login no registry",
                    "run": 'echo "$REGISTRY_TOKEN" | docker login "$REGISTRY" -u "$REGISTRY_USER" '
                    "--password-stdin",
                    "env": {
                        "REGISTRY": "${{ vars.REGISTRY }}",
                        "REGISTRY_USER": "${{ vars.REGISTRY_USER }}",
                        "REGISTRY_TOKEN": "${{ secrets.REGISTRY_TOKEN }}",
                    },
                },
                {
                    "id": "push",
                    "name": "Build e push com tag imutavel",
                    "run": (
                        f'image="${{{{ vars.REGISTRY }}}}/{sid}:${{{{ github.sha }}}}"\n'
                        f'docker build -t "$image" {root}\n'
                        'docker push "$image"\n'
                        'digest=$(docker inspect --format="{{index .RepoDigests 0}}" "$image")\n'
                        'echo "image=$digest" >> "$GITHUB_OUTPUT"'
                    ),
                },
            ],
        }
        if not needs:
            del jobs[f"build-{sid}"]["needs"]
        builds.append(f"build-{sid}")
    images = " ".join(
        f"{b.removeprefix('build-')}=${{{{ needs.{b}.outputs.image }}}}" for b in builds
    )
    jobs["deploy-staging"] = {
        "runs-on": "ubuntu-latest",
        "needs": builds,
        "environment": "staging",
        "concurrency": {"group": "deploy-staging", "cancel-in-progress": False},
        "steps": [
            CHECKOUT,
            {"name": "Deploy em staging", "run": f"./deploy/deploy.sh staging {images}"},
            {"name": "Smoke test", "run": "./deploy/smoke.sh staging"},
        ],
    }
    jobs["deploy-production-canary"] = {
        "runs-on": "ubuntu-latest",
        "needs": ["deploy-staging", *builds],
        "environment": "production",
        "concurrency": {"group": "deploy-production", "cancel-in-progress": False},
        "steps": [
            CHECKOUT,
            {
                "name": "Canary (pequena fatia do trafego)",
                "run": f"./deploy/deploy.sh production-canary {images}",
            },
            {
                "name": "Conferir SLO do canary (burn rate e erros)",
                "run": "./deploy/check-slo.sh production-canary 15m",
            },
            {"name": "Promover para 100%", "run": f"./deploy/promote.sh production {images}"},
            {"name": "Smoke test", "run": "./deploy/smoke.sh production"},
        ],
    }
    jobs["rollback-production"] = {
        "runs-on": "ubuntu-latest",
        "needs": ["deploy-production-canary"],
        "if": "failure() && github.event_name == 'push'",
        "environment": "production",
        "steps": [
            CHECKOUT,
            {"name": "Voltar para a versao anterior", "run": "./deploy/rollback.sh production"},
        ],
    }
    workflow = {
        "name": "delivery",
        "on": {"push": {"branches": ["main"]}, "pull_request": {}},
        "permissions": {"contents": "read"},
        "concurrency": {
            "group": "${{ github.workflow }}-${{ github.ref }}",
            "cancel-in-progress": False,
        },
        "jobs": jobs,
    }
    header = (
        "# Pipeline proposto pela Luma: teste, imagem imutavel, staging, canary com aprovacao,\n"
        "# checagem de SLO, promocao e rollback automatico. Revise antes de usar.\n"
    )
    body = yaml.safe_dump(workflow, sort_keys=False, allow_unicode=True, width=120)
    return header + body, tuple(gaps)


TERRAFORM_BASELINE = """\
# Base de Terraform proposta pela Luma, neutra de nuvem.
# A escolha de nuvem ainda nao foi feita: declare o provider e o backend do time.

terraform {
  required_version = ">= 1.9.0, < 2.0.0"

  required_providers {
    # exemplo: aws = { source = "hashicorp/aws", version = "~> 5.0" }
  }

  # Estado remoto com trava e criptografia. Escolha um:
  # backend "s3" {
  #   bucket = "...", key = "<servico>/<ambiente>.tfstate", use_lockfile = true, encrypt = true
  # }
  # backend "gcs" { bucket = "...", prefix = "<servico>/<ambiente>" }
  # backend "azurerm" { ... }
}

variable "environment" {
  type        = string
  description = "staging ou production"
  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment deve ser staging ou production."
  }
}

variable "service" {
  type        = string
  description = "Nome do servico (igual ao mapa de servicos da Luma)"
}

variable "owner" {
  type        = string
  description = "Time dono do servico"
}

locals {
  # Aplique em todos os recursos: facilita custo, inventario e correlacao de incidentes.
  common_tags = {
    service     = var.service
    environment = var.environment
    owner       = var.owner
    managed_by  = "terraform"
  }
}

# Recursos com dados (bancos, buckets) em producao:
#   lifecycle { prevent_destroy = true }
#   deletion_protection = true
#   criptografia em repouso ativada e acesso publico bloqueado
# Rode sempre: terraform fmt -check, terraform validate, terraform plan revisado por outra pessoa.
"""

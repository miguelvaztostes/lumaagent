"""Terraform baselines per public cloud.

Each baseline pins Terraform and the provider, configures remote state with locking and
encryption, enforces common tags and lists the guardrails a person should keep. Values that
belong to the team (account, subscription, tenancy, bucket names) stay as variables or as
partial backend configuration passed at ``terraform init`` time, never as literals.
"""

from dataclasses import dataclass
from enum import StrEnum


class Cloud(StrEnum):
    AZURE = "azure"
    OCI = "oci"
    AWS = "aws"
    GCP = "gcp"
    CUSTOM = "custom"


@dataclass(frozen=True)
class CloudSpec:
    title: str
    required_version: str
    provider_block: str
    backend: str
    provider: str
    variables: str
    guardrails: tuple[str, ...]
    gaps: tuple[str, ...]


COMMON = """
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
"""

SPECS: dict[Cloud, CloudSpec] = {
    Cloud.AZURE: CloudSpec(
        title="Microsoft Azure",
        required_version=">= 1.9.0, < 2.0.0",
        provider_block='azurerm = { source = "hashicorp/azurerm", version = "~> 4.0" }',
        backend="""  # Estado no Azure Storage com trava por lease de blob e login pelo Entra ID.
  # Passe os valores no init: terraform init -backend-config=backend.hcl
  backend "azurerm" {
    use_azuread_auth = true
    # resource_group_name  = "..."
    # storage_account_name = "..."
    # container_name       = "tfstate"
    # key                  = "<servico>/<ambiente>.tfstate"
  }""",
        provider="""provider "azurerm" {
  features {}
  subscription_id                 = var.subscription_id
  resource_provider_registrations = "none"
  storage_use_azuread             = true
}
""",
        variables="""
variable "subscription_id" {
  type        = string
  description = "Assinatura Azure do ambiente"
}

variable "location" {
  type        = string
  description = "Regiao Azure, por exemplo brazilsouth"
  default     = "brazilsouth"
}
""",
        guardrails=(
            'Storage: https_traffic_only_enabled = true, min_tls_version = "TLS1_2", '
            "allow_nested_items_to_be_public = false, shared_access_key_enabled = false",
            "Bancos e Key Vault: public_network_access_enabled = false e Private Endpoint",
            "Key Vault: purge_protection_enabled = true e soft delete",
            'NSG: nunca source_address_prefix = "*" ou "Internet" fora de portas web',
            "Resource locks (azurerm_management_lock) em recursos com dados em producao",
        ),
        gaps=(
            "Informar assinatura, resource group e storage account do estado",
            "Confirmar a versao atual do provider azurerm no registry",
        ),
    ),
    Cloud.OCI: CloudSpec(
        title="Oracle Cloud Infrastructure",
        required_version=">= 1.12.0, < 2.0.0",
        provider_block='oci = { source = "oracle/oci", version = "~> 7.0" }',
        backend="""  # Backend nativo do OCI Object Storage (Terraform >= 1.12) com trava de estado.
  # Passe os valores no init: terraform init -backend-config=backend.hcl
  backend "oci" {
    # bucket    = "tfstate"
    # namespace = "<namespace do object storage>"
    # key       = "<servico>/<ambiente>.tfstate"
    # region    = "sa-saopaulo-1"
    # auth      = "InstancePrincipal" ou perfil do arquivo de config
  }""",
        provider="""provider "oci" {
  region = var.region
  # Autenticacao pelo arquivo ~/.oci/config, instance principal ou workload identity.
  # Nunca coloque chave privada ou fingerprint neste arquivo.
}
""",
        variables="""
variable "region" {
  type        = string
  description = "Regiao OCI, por exemplo sa-saopaulo-1"
  default     = "sa-saopaulo-1"
}

variable "compartment_ocid" {
  type        = string
  description = "Compartment do servico; nunca use o root"
}
""",
        guardrails=(
            'Buckets: access_type = "NoPublicAccess" e versioning = "Enabled"',
            "Security lists e NSGs: nada de 0.0.0.0/0 fora de portas web",
            "Compartment por servico e ambiente; IAM por grupo, nunca manage all-resources",
            "Banco Autonomous: is_mtls_connection_required = true e acesso por private endpoint",
            "Use freeform_tags = local.common_tags ou defined tags do namespace do time",
        ),
        gaps=(
            "Informar namespace, bucket e regiao do estado",
            "Confirmar a versao atual do provider oracle/oci no registry",
        ),
    ),
    Cloud.AWS: CloudSpec(
        title="Amazon Web Services",
        required_version=">= 1.10.0, < 2.0.0",
        provider_block='aws = { source = "hashicorp/aws", version = "~> 6.0" }',
        backend="""  # Estado no S3 com trava nativa (use_lockfile) e criptografia.
  # Passe os valores no init: terraform init -backend-config=backend.hcl
  backend "s3" {
    use_lockfile = true
    encrypt      = true
    # bucket = "..."
    # key    = "<servico>/<ambiente>.tfstate"
    # region = "sa-east-1"
  }""",
        provider="""provider "aws" {
  region = var.region
  default_tags {
    tags = local.common_tags
  }
}
""",
        variables="""
variable "region" {
  type        = string
  description = "Regiao AWS, por exemplo sa-east-1"
  default     = "sa-east-1"
}
""",
        guardrails=(
            "S3: aws_s3_bucket_public_access_block com tudo true e criptografia SSE-KMS",
            "RDS: deletion_protection, storage_encrypted = true e publicly_accessible = false",
            "Security groups: nada de 0.0.0.0/0 fora de portas web",
            'IAM: menor privilegio, sem "Action": "*"',
        ),
        gaps=(
            "Informar bucket e regiao do estado",
            "Confirmar a versao atual do provider aws no registry",
        ),
    ),
    Cloud.GCP: CloudSpec(
        title="Google Cloud",
        required_version=">= 1.9.0, < 2.0.0",
        provider_block='google = { source = "hashicorp/google", version = "~> 7.0" }',
        backend="""  # Estado no Cloud Storage (trava nativa do backend gcs).
  backend "gcs" {
    # bucket = "..."
    # prefix = "<servico>/<ambiente>"
  }""",
        provider="""provider "google" {
  project        = var.project_id
  region         = var.region
  default_labels = local.common_tags
}
""",
        variables="""
variable "project_id" {
  type        = string
  description = "Projeto GCP do ambiente"
}

variable "region" {
  type        = string
  description = "Regiao GCP, por exemplo southamerica-east1"
  default     = "southamerica-east1"
}
""",
        guardrails=(
            'Buckets: uniform_bucket_level_access = true e public_access_prevention = "enforced"',
            "Nunca conceder papel a allUsers ou allAuthenticatedUsers",
            "Cloud SQL: deletion_protection = true e ip privado",
            "Firewall: nada de 0.0.0.0/0 fora de portas web",
        ),
        gaps=(
            "Informar projeto e bucket do estado",
            "Confirmar a versao atual do provider google no registry",
        ),
    ),
    Cloud.CUSTOM: CloudSpec(
        title="Outra nuvem ou customizada",
        required_version=">= 1.9.0, < 2.0.0",
        provider_block='# exemplo: nome = { source = "namespace/nome", version = "~> X.0" }',
        backend="""  # Estado remoto com trava e criptografia. Escolha o backend da sua nuvem.""",
        provider="# Declare aqui o provider da sua nuvem, sem credenciais no arquivo.\n",
        variables="",
        guardrails=(
            "Estado remoto com trava e criptografia",
            "Recursos com dados: prevent_destroy, protecao de exclusao e criptografia",
            "Nada aberto para a internet fora de portas web",
        ),
        gaps=("Escolher o provider e o backend de estado remoto",),
    ),
}


def baseline(cloud: Cloud) -> str:
    spec = SPECS[cloud]
    guardrails = "\n".join(f"#   - {item}" for item in spec.guardrails)
    return f"""\
# Base de Terraform proposta pela Luma para {spec.title}.
# Rascunho para revisao humana: nada aqui foi aplicado.

terraform {{
  required_version = "{spec.required_version}"

  required_providers {{
    {spec.provider_block}
  }}

{spec.backend}
}}

{spec.provider}{spec.variables}{COMMON}
# Guardrails para os recursos deste servico:
{guardrails}
#   - lifecycle {{ prevent_destroy = true }} em recursos com dados de producao
# Rode sempre: terraform fmt -check, terraform validate e plan revisado por outra pessoa.
"""


def gaps(cloud: Cloud) -> tuple[str, ...]:
    return SPECS[cloud].gaps

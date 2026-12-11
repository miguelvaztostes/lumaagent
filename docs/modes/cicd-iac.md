# Modos CI/CD e infraestrutura como codigo (T27)

Os dois modos so leem e propoem. Nada e aplicado, nenhum pipeline e disparado e nenhum
`terraform apply` ou `ansible-playbook` roda pela Luma.

## CI/CD

| Endpoint | Entrada | Artefato |
| --- | --- | --- |
| `POST /v1/sessions/$SID/cicd/review` | snapshot do repositorio (mesmo formato do discovery) | `cicd/pipeline-review.md` |
| `POST /v1/sessions/$SID/cicd/pipeline` | `{"service_map_artifact_id": "..."}` aprovado | `cicd/github-actions-delivery.yml` |

Regras da revisao (GitHub Actions e GitLab CI): segredo literal, `permissions` ausente ou
`write-all`, `pull_request_target` com checkout do PR, runner proprio em PR, action sem SHA,
`curl | sh`, segredo impresso no log, falha ignorada, entrega sem `environment`, sem `needs`
ou sem `concurrency`, pipeline sem testes e entrega em producao automatica no GitLab.

O pipeline proposto segue: testes por servico, imagem imutavel por digest, staging com smoke test,
canary em producao atras de `environment: production` (aprovacao humana), checagem de SLO,
promocao e rollback automatico em falha. Os comandos de entrega chamam `deploy/*.sh`, que o time
escreve para a sua plataforma. As actions vem por tag e ficam como lacuna para fixar por SHA.

## Infraestrutura como codigo

| Endpoint | Entrada | Artefato |
| --- | --- | --- |
| `POST /v1/sessions/$SID/iac/review` | snapshot | `iac/review.md` |
| `POST /v1/sessions/$SID/iac/baseline` | `{"cloud": "azure"}` (azure, oci, aws, gcp ou custom; padrao custom) | `iac/terraform/baseline-<cloud>.tf` |

Terraform: segredo literal, regra aberta para a internet em porta que nao e 80/443, ACL publica,
armazenamento sem criptografia, banco publico, IAM com `*`, sem protecao contra exclusao, sem
snapshot final, versao do Terraform e dos providers sem fixar, estado local.

Ansible: segredo literal, TLS sem validar, erro ignorado, `hosts: all`, `shell`/`command`,
`curl | sh` e play sem `serial`.

A base de Terraform e gerada por nuvem publica. Azure e OCI sao as prioridades, AWS e GCP tambem
estao prontas e `custom` deixa provider e backend para o time. Cada base fixa versoes, usa estado
remoto com trava (azurerm com Entra ID, backend nativo `oci` do Terraform >= 1.12, s3 com
`use_lockfile`, gcs), padroniza tags e lista os guardrails da nuvem. Assinatura, tenancy, projeto e
buckets ficam em variaveis ou em `-backend-config`, nunca no arquivo. A revisao de IaC tambem
reconhece riscos de Azure (rede publica, blob publico, HTTP, TLS antigo, NSG aberto), OCI (bucket
publico, security list aberta) e GCP (`allUsers`).

As revisoes sao por regras fixas, linha a linha. Elas apontam onde olhar; uma pessoa confirma.
Arquivos excluidos do snapshot (`.env`, chaves, estados do Terraform) nunca sao lidos.

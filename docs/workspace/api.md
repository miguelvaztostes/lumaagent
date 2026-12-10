# Workspace - T16

## Autenticacao

`Authorization: Bearer <token>`. `LUMA_API_TOKENS` lista grants com `sha256`, `tenant_id`,
`subject` e `roles` (`viewer`, `responder`). Sem token valido: 401. Sem papel: 403. Sem banco ou
autenticador configurados: 503.

## Endpoints

| Metodo | Caminho | Papel | Observacoes |
|---|---|---|---|
| GET | `/v1/investigations?state=&limit=` | viewer | ate 100, mais recentes primeiro |
| POST | `/v1/investigations` | responder | `{resource_id, incident_id?}`; 202 e job na fila |
| GET | `/v1/investigations/{id}` | viewer | estado, orcamento, rodadas, hipoteses, lacunas, feedback |
| GET | `/v1/investigations/{id}/timeline` | viewer | evento, estados (com ator), evidencias, feedback |
| GET | `/v1/investigations/{id}/evidence` | viewer | resumos redigidos e proveniencia |
| POST | `/v1/investigations/{id}/cancel` | responder | 409 se ja terminou |
| POST | `/v1/investigations/{id}/feedback` | responder | `{verdict, outcome?, actual_cause?, action_taken?}`; 409 se nao terminou |

`verdict`: `confirmed`, `partially_correct`, `incorrect`, `false_positive`.
`outcome`: `resolved`, `mitigated`, `unresolved`, `unknown`. Campos extras: 422.

## UI

`GET /workspace`: lista com filtro por estado, detalhe com hipoteses, lacunas, timeline,
evidencias, cancelar e registrar feedback. CSP estrita, sem HTML montado a partir de dados.

## Worker

`InvestigationWorker(factory, runner, worker_id=...)`: `run_once(tenant_id)` ou
`drain([tenants])`. Ver ADR-0009 para leases, tentativas e retomada.

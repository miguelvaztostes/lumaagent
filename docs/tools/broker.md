# Tool Broker - T05

## Ferramentas disponiveis (v1)

| Tool                | Capacidade          | Argumentos                                             |
|---------------------|---------------------|--------------------------------------------------------|
| `describe_resource` | `describe_resource` | nenhum                                                 |
| `query_metric`      | `query_metric`      | `metric`, `start`, `end`, `step_seconds`, `aggregation` |
| `list_alerts`       | `list_alerts`       | `start`, `end`, `limit`                                |

Janelas exigem timezone, `end > start` e no maximo 7 dias no contrato; a politica do tenant
normalmente limita mais (padrao 6 h).

## Negacoes (`DenyReason`)

`investigation_expired`, `budget_exhausted`, `unknown_tool`, `invalid_arguments`,
`resource_not_found`, `no_policy`, `tenant_mismatch`, `tool_not_allowed`, `provider_not_allowed`,
`environment_not_allowed`, `window_too_large`, `no_connector`, `sensitivity_not_allowed`.

## Resultado

`ConnectorResult` sempre traz `status` (`ok`, `no_data`, `unsupported`, `error`), `provider`,
`capability`, `source_ref`, `retrieved_at` e `sensitivity`. O conteudo e dado nao confiavel:
o investigador nunca o trata como instrucao.

## Conector mock

`MockConnector` serve fixtures deterministicas por `external_id`, registra chamadas e simula
capacidade ausente, lentidao e falha. Usado em CI e no desenvolvimento offline.

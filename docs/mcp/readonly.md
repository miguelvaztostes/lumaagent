# Gate MCP somente leitura - T15

`luma.mcp.McpGateway` fica entre o Luma e servidores MCP registrados pelo operador.

## Registro (server-side, por tenant)

`McpServerRegistration(tenant_id, server_id, allowed_tools, pinned_tool_hashes,
call_quota_per_investigation)`. O transporte (endereco, credencial) e montado pelo operador; nada
em requisicao, saida de modelo ou resultado de ferramenta cria ou altera servidor.

## Inspecao (`inspect`)

Chama `tools/list` e decide por ferramenta:

| Regra | Motivo de bloqueio |
|---|---|
| fora da allowlist do operador | `not_allowlisted` |
| sem `readOnlyHint: true` | `not_read_only` |
| `destructiveHint: true` | `destructive` |
| hash de nome+descricao+schema+anotacoes diferente do fixado | `definition_changed` |
| schema nao plano ou com tipos nao primitivos | `unsafe_schema` |

Listagem invalida ou com mais de 64 ferramentas falha fechada.

## Chamada (`call`)

Nega `unknown_server` (inclusive servidor de outro tenant), `not_inspected`, `tool_disabled`,
`invalid_arguments` (chave extra, tipo errado, enum fora, string > 256) e `quota_exhausted`.
Saida: so blocos `text`, sem caracteres de controle, ate 4.000 caracteres, redigida e devolvida com
`as_untrusted()`. `isError` ou falha de transporte viram `error`. Auditoria registra fingerprint
dos argumentos, status, motivo e duracao.

## Pendente

Transporte MCP real e exposicao ao investigador via Tool Broker.

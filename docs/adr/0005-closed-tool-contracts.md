# ADR-0005: Contratos fechados de conector e Tool Broker

- Status: aceito
- Data: 2026-12-10

## Decisao

- Conectores implementam o `Connector` Protocol com capacidades tipadas (`health`,
  `describe_resource`, `list_alerts`, `query_metric`, `query_logs`, `query_traces`,
  `list_changes`, `get_dependencies`). O que a fonte nao suporta retorna `UNSUPPORTED`; ausencia de
  dados e `NO_DATA` ou ponto com `value=None`, nunca zero.
- O modelo so propoe `ToolCall(tool, resource_id, arguments)`. Nao existe campo para tenant,
  provider, host, URL ou query livre; metricas sao chaves de catalogo (`cpu.util`), nunca
  PromQL/expressao Zabbix.
- O Tool Broker e o unico caminho ate um conector. Ordem de verificacao: deadline, budget, tool
  conhecida, schema de argumentos, recurso no tenant do contexto, politica do tenant, conector do
  par (tenant, provider), capacidade, execucao com timeout, proveniencia e sensibilidade do
  resultado, limite de saida, auditoria.
- `ToolPolicy` e uma allowlist por tenant (tools, providers, ambientes, janela maxima, teto de
  sensibilidade). Tudo que nao esta listado e negado. `PolicyDecision` carrega a versao da politica.
- Recurso inexistente e recurso de outro tenant recebem a mesma negacao (`resource_not_found`).
- Toda chamada, permitida ou negada, gera `ToolAuditRecord` com fingerprint SHA-256 dos argumentos,
  sem argumentos ou saida em claro. Tentativas negadas tambem consomem budget.
- Erros de conector viram `ERROR` com mensagem generica; a excecao original nao e propagada.

## Consequencias

- Cada conector real (T06/T07) precisa de contract tests contra este Protocol.
- O contador de budget e em memoria por processo; a persistencia acompanha a maquina de estados
  (T10). Cache, circuit breaker e quota por integracao ficam para os conectores reais.
- Timeout nao interrompe a thread do conector; conectores reais devem impor timeout de I/O proprio.

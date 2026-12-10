# Investigador - T10

`Investigator.run(InvestigationInput)` executa uma investigacao ate um estado terminal e devolve
`InvestigationReport` (estado, hipoteses, evidencias, lacunas, limitacoes, proximos passos,
contadores e motivo de parada). Decisoes em [ADR-0006](../adr/0006-bounded-investigator.md).

## Fases

1. **ENRICHING**: `describe_resource`, `list_alerts` e a metrica primaria do alerta (com baseline de
   24 h antes) na janela padrao de 1 h, sempre pelo Tool Broker.
2. **INVESTIGATING**: pedido `investigator.plan@v1` (1 a 3 hipoteses com consulta discriminante),
   execucao das consultas, pedido `investigator.assess@v1`, repetido ate `finished`, sem novas
   consultas ou orcamento esgotado.
3. **REVIEWING**: regras deterministicas definem estado final e confianca; hipoteses sao gravadas.

## Garantias

- Alerta, hipoteses e evidencias vao ao modelo como `UNTRUSTED_DATA`.
- Recurso de outro tenant, ferramenta desconhecida ou argumentos invalidos viram lacunas auditadas,
  nunca acoes.
- Cancelamento e checado antes de cada chamada de modelo e de ferramenta.
- `InMemoryInvestigationStore` (testes) e `PostgresInvestigationStore` (RLS por tenant).

## Lacunas

- O worker que consome a fila e chama `run` entra com a API de workspace (T16).
- Consultas da mesma rodada rodam em sequencia; paralelismo com teto fica para depois do benchmark.

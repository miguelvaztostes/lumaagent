# ADR 0017 - Observabilidade do próprio agente

Status: aceito (T33)

## Contexto

Para testar a Luma num laboratório real precisamos ver o agente funcionando: requisições, webhooks,
chamadas ao modelo, ferramentas e o worker. Métricas e logs são também uma superfície de vazamento.

## Decisão

- Logs em JSON com `request_id` (cabeçalho `X-Request-ID` aceito só se casar `^[A-Za-z0-9._-]{8,64}$`,
  senão gerado). O log de acesso usa o template da rota, nunca o caminho cru com ids ou query string.
- Métricas Prometheus num registro próprio. Rótulos só de baixa cardinalidade e sem dados de cliente:
  método, template de rota, status, nome da ferramenta, modelo, resultado. Nunca tenant, recurso,
  token ou texto.
- `/metrics` da API responde 404 até existir `LUMA_METRICS_TOKEN` com 32+ caracteres; depois exige
  Bearer comparado em tempo constante. O worker expõe métricas só na rede interna
  (`LUMA_WORKER_METRICS_PORT`).
- Falha de telemetria nunca derruba a requisição nem a investigação.
- No laboratório, Prometheus fica só na rede interna e Grafana em `127.0.0.1:3000` com senha do `.env`.

## Consequências

Traces OpenTelemetry ficam para depois: o `request_id` já correlaciona logs, e o exportador entra
quando houver coletor definido no ambiente do cliente.

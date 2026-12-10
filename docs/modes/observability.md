# Modo Observabilidade tecnica (T22)

Entrada: um mapa de servicos **aprovado** (do modo Descoberta). Saida: rascunhos para revisao.

| Arquivo | Conteudo |
| --- | --- |
| `observability/instrumentation-plan.md` | Por servico: pacotes OpenTelemetry da linguagem, o que ja existe, o que falta (tracing, metricas HTTP, logs JSON, health) e exporters USE para bancos e filas |
| `observability/otel-collector.yaml` | Collector com OTLP, `memory_limiter`, `batch`, health check e exportadores com endpoints `${env:...}` |
| `observability/alerts/symptoms.rules.yaml` | Alertas por sintoma por servico: taxa de erro, p95 e falta de trafego, com `runbook_url` |
| `observability/dashboards/<servico>.json` | Dashboard Grafana com os quatro sinais de ouro |

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/v1/sessions/$SID/observability \
  -d '{"service_map_artifact_id":"...","error_ratio":0.05,"latency_p95_seconds":1,"for_minutes":10}'
```

As metricas seguem a convencao HTTP do OpenTelemetry exportada para Prometheus
(`http_server_request_duration_seconds`, label `service_name`). Ajuste os nomes se o ambiente
usar outra convencao. Nada e aplicado: baixe os arquivos aprovados e aplique pelo seu pipeline.

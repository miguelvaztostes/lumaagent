# Modo SLO e disponibilidade (T23)

Entrada: um mapa de jornadas **aprovado**. Para cada jornada com rotas, a Luma propoe:

| Arquivo | Conteudo |
| --- | --- |
| `slo/slos.yaml` | SLO de disponibilidade (sem 5xx) e de latencia (abaixo do limite) por jornada, com orcamento de erro em minutos |
| `slo/recording.rules.yaml` | Razoes de erro por jornada em 5m, 30m, 1h, 6h e 3d, filtradas por `service_name` e `http_route` |
| `slo/burn-rate.rules.yaml` | Alertas multi-janela do SRE Workbook: 14,4x (1h e 5m) e 6x (6h e 30m) chamam; 1x (3d e 6h) abre ticket |
| `slo/error-budget-policy.yaml` | Politica de uso do orcamento: o que muda acima de 50%, entre 0 e 50% e com orcamento esgotado |

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/v1/sessions/$SID/slo \
  -d '{"journey_map_artifact_id":"...","availability":0.995,"latency":0.99,"latency_threshold_seconds":0.5}'
```

## Backtest

`POST /v1/slo/backtest` recebe amostras `{at, good, total}` (ate 50 mil) e a meta, e devolve SLI,
orcamento restante, quando cada alerta teria disparado e quantas amostras nao tinham dados.
Amostra sem eventos nunca conta como boa nem como ruim. Use dados reais do Prometheus para
comparar a meta proposta com o historico antes de aprovar o SLO.

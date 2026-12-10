# Conector Loki - T15

Adaptador somente leitura para Loki 2.x e 3.x, direto ou via proxy de datasource do Grafana
(`https://grafana/api/datasources/proxy/uid/<uid>`).

## Capacidades

| Capacidade | Endpoint | Observacoes |
|---|---|---|
| `health` | `/loki/api/v1/status/buildinfo` | so aceita majors 2 e 3 |
| `describe_resource` | `/loki/api/v1/series` | streams da ultima hora para o alvo |
| `query_logs` | `/loki/api/v1/query_range` | template do catalogo, `direction=backward`, `limit` |
| demais | - | `UNSUPPORTED` |

## Templates

`errors`, `warnings`, `oom`, `restarts`, `timeouts`, `recent`. Cada um comeca por
`{<label>="<external_id>"}`; o label padrao e `host` e pode ser trocado por conexao
(`target_label`, validado). Template desconhecido devolve `UNSUPPORTED` sem chamar o Loki.

## Seguranca

- `GET` apenas, allowlist de endpoints, sem redirecionamento, HTTPS obrigatorio fora do lab,
  limite de 8 MiB por resposta, timeout por conexao.
- Token por tenant via `env:LUMA_CONNECTOR_SECRET_*`; `X-Scope-OrgID` fixo na conexao.
- Erros sanitizados: nunca carregam corpo, URL ou token.
- Linhas fora da janela ou vazias sao descartadas; caracteres de controle viram espaco; mensagem
  limitada a 1.000 caracteres. Pagina cheia marca `truncated`.

## Evidencia

O Evidence Engine resume logs em contagem, intervalo, niveis e ate 5 padroes mais frequentes
(numeros, UUIDs e hex viram `<n>`), sempre redigido. Nao validado ainda contra Loki real.

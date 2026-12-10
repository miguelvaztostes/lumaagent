# Conector Prometheus - T07

Adaptador somente leitura sobre a HTTP API do Prometheus, um por tenant, no mesmo contrato do
conector Zabbix.

## Versoes suportadas

Prometheus **2.x e 3.x** (`/api/v1/status/buildinfo`). Outras versoes falham fechado.

## Sem query livre

O modelo so escolhe uma chave do catalogo. O servidor monta a PromQL a partir de um template fixo
e substitui `__LUMA_SELECTOR__` por `instance="<external_id>"`, com o valor escapado como string
PromQL e validado por allowlist de caracteres. Template sem seletor e recusado (toda consulta fica
restrita ao alvo).

| Chave Luma           | Template (resumo)                                   | Unidade  |
|----------------------|-----------------------------------------------------|----------|
| `cpu.util`           | `100 * (1 - avg(rate(node_cpu_seconds_total{idle})))` | percent |
| `cpu.load1`          | `node_load1`                                        | load     |
| `mem.util`           | `1 - MemAvailable / MemTotal` (x100)                | percent  |
| `disk.root.used_pct` | `1 - avail / size` em `/` (x100)                    | percent  |
| `agent.available`    | `up`                                                | bool     |
| `http.error_ratio`   | `5xx / total` (x100)                                | percent  |
| `http.latency.p95`   | `histogram_quantile(0.95, ...)`                     | seconds  |

As chaves `cpu.util`, `mem.util`, `disk.root.used_pct`, `cpu.load1` e `agent.available` existem
tambem no Zabbix com a mesma semantica e unidade, o que permite comparar fontes.

## Seguranca e limites

- Apenas `GET` em `/api/v1/query`, `/api/v1/query_range` e `/api/v1/status/buildinfo`.
- HTTPS obrigatorio (HTTP so com `allow_insecure_http` em laboratorio), sem credenciais na URL,
  TLS verificado, sem redirect, timeout de 10 s, resposta ate 8 MiB.
- Token opcional (`Authorization: Bearer`) via `env:LUMA_CONNECTOR_SECRET_*`.
- `step` e elevado automaticamente para nunca passar de 2.000 pontos por consulta.
- `NaN`/`Inf` nao viram dado; lacunas ficam `None`; multiplas series sao agregadas.
- Alertas vem da serie `ALERTS{alertstate="firing"}` na janela (inicio e fim aproximados ao step).

## Lacunas

- Validacao contra Prometheus real de laboratorio pendente.
- Label do alvo fixo em `instance`; mapeamentos por servico/pod chegam com a topologia (T14).

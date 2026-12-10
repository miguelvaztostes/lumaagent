# Gateway de diagnostico - T13

Decisoes em [ADR-0007](../adr/0007-diagnostic-gateway.md).

## Componentes

- `GatewayAgent` (host do cliente): valida e executa checks aprovados sobre `/proc`.
- `GatewayServer` (lab/fixture): listener mTLS com frames de tamanho prefixado.
- `GatewayClient` (Luma): monta requisicoes assinadas a partir do registro do tenant.
- `TlsSocketTransport` / `InProcessTransport`; `client_context` / `server_context` (TLS 1.3).

## Checks

| Check | Parametros | Saida |
|---|---|---|
| `load_average` v1 | nenhum | load1/5/15, runnable, processes |
| `memory_info` v1 | nenhum | total, disponivel, % usado, swap |
| `uptime` v1 | nenhum | segundos |
| `top_processes` v1 | `limit` 1-20, `sort` cpu/memory | pid, nome (32 chars), cpu_ticks, rss_kb |

## Negacoes

`bad_signature`, `malformed`, `wrong_gateway`, `wrong_target`, `expired`, `replay`,
`rate_limited`, `unknown_check`, `version_mismatch`, `invalid_params`. Erros e timeouts nao trazem
conteudo de arquivo nem caminho.

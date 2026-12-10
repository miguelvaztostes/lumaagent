# Suite de seguranca e carga (T18)

Cada risco do plano tem um teste automatizado que roda no CI, sem rede e sem modelo real.

| Risco | Controle | Teste |
| --- | --- | --- |
| Injecao de prompt em dados de ferramenta | Dados de conector so chegam ao modelo como `UNTRUSTED_DATA`; ferramentas fora do registro sao negadas; referencias forjadas nao sustentam hipotese | `tests/integration/test_security_injection.py` |
| IDOR entre tenants | Recurso de outro tenant responde como inexistente no broker, na API e no workspace | `test_security_injection.py`, `tests/unit/tools/test_broker.py`, `tests/integration/test_workspace.py` |
| SSRF por URL de conector | `luma.connectors.egress`: bloqueia metadata de nuvem, link-local, multicast, `0.0.0.0` e loopback fora do laboratorio; redirects desligados | `tests/security/test_egress_and_quota.py` |
| Segredo em log ou erro | Token so no header, `SecretStr`, erros saneados, auditoria so com fingerprint | `tests/contract/test_secrets_never_logged.py` |
| Abuso de fonte por um tenant | `TenantQuota` (janela deslizante por tenant, padrao 120 chamadas/min) alem do orcamento por investigacao; memoria de contagem limitada | `tests/security/test_egress_and_quota.py` |
| Tempestade de alertas com reenvio | Deduplicacao por `(tenant, source, source_event_id)`, nonce unico, p95 abaixo de 1 s com 8 threads | `tests/integration/test_ingestion.py` (storm) |
| Worker morre no meio do job | Lease expira, outro worker termina uma vez so | `tests/integration/test_recovery.py`, `tests/integration/test_workspace.py` |

## Limites conhecidos

- O guard de egress valida o host configurado, nao o IP resolvido por DNS. Em piloto, restrinja a
  saida do container por firewall (T19).
- O teste de carga mede o caminho de ingestao em processo; carga HTTP real fica para o laboratorio.

# Ingestao de eventos - T04

## Fluxo

```text
POST /v1/ingest/{integration_id}
  -> limite de corpo (256 KiB) e Content-Type application/json
  -> integracao ativa (RLS por app.integration_id)
  -> segredo resolvido no servidor (secret_ref)
  -> HMAC + timestamp (+/- 5 min)
  -> tenant da integracao (app.tenant_id) e tenant ativo
  -> schema fechado da origem -> evento normalizado (UTC)
  -> nonce (replay / conflito)
  -> recurso cadastrado no tenant (provider + external_id)
  -> dedup do evento -> investigacao RECEIVED -> job na fila
  -> 202 com event_id, investigation_id e duplicate
```

## Assinatura

Cabecalhos obrigatorios:

| Cabecalho          | Valor                                                        |
|--------------------|--------------------------------------------------------------|
| `X-Luma-Timestamp` | Unix epoch em segundos                                       |
| `X-Luma-Nonce`     | 16 a 128 caracteres `[A-Za-z0-9_-]`, unico por entrega       |
| `X-Luma-Signature` | `v1=` + hex(HMAC-SHA256(segredo, `"{ts}.{nonce}." + corpo`)) |

## Contratos

**Zabbix** (media type webhook da Luma, um evento por requisicao):

```json
{
  "event_id": "4242",
  "status": "PROBLEM",
  "severity": "High",
  "host": "lente-web-01",
  "name": "CPU utilization above 90%",
  "occurred_at": "2026-12-10T11:58:00Z",
  "tags": [{"tag": "service", "value": "lente"}]
}
```

`host` deve existir como recurso `provider=zabbix`, `external_id=<host>` no tenant. Severidades:
Not classified/Information -> info, Warning -> warning, Average/High -> high, Disaster -> critical.

**Alertmanager** (webhook v4): cada alerta do grupo vira um evento. Exige labels `alertname` e
`instance`; `instance` deve existir como recurso `provider=prometheus`. O grupo e atomico: se um
alerta for invalido, nada e gravado. Annotations nao sao persistidas nesta tarefa.

## Respostas

| Codigo | Motivo                                                            |
|--------|-------------------------------------------------------------------|
| 202    | Aceito (inclusive duplicado, com `duplicate: true`)               |
| 401    | Falha de autenticacao (mensagem unica)                            |
| 403    | Tenant inativo                                                    |
| 409    | Nonce reutilizado com corpo diferente                             |
| 413    | Corpo acima de 256 KiB                                            |
| 415    | Content-Type diferente de JSON                                    |
| 422    | Payload fora do contrato ou recurso nao cadastrado no tenant      |
| 503    | Ingestao nao configurada (`LUMA_DATABASE_URL` ausente)            |

## Lacunas conhecidas

- Alertmanager nao assina requisicoes: precisa de relay assinador ou decisao de outro mecanismo.
- Sem quota/rate limit por integracao ainda.
- Cadastro de integracoes somente via repositorio.

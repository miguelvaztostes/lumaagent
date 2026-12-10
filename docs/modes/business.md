# Modo observabilidade de negocio (T25)

Entrada: um mapa de jornadas **aprovado** e, se houver, um SLO **aprovado** (`slo_spec`).

| Arquivo | Conteudo |
| --- | --- |
| `business/kpis.yaml` | Por jornada: KPIs proxy (funcionam hoje, pela metrica HTTP do OpenTelemetry), KPIs de negocio (pedem um contador no codigo), onde instrumentar, atributos permitidos e os SLOs da mesma jornada |
| `business/dashboard.json` | Dashboard Grafana com uma linha por jornada e um painel por KPI |

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/v1/sessions/$SID/business \
  -d '{"journey_map_artifact_id":"...","slo_spec_artifact_id":"..."}'
```

## Catalogo de KPIs

| Jornada | Contadores sugeridos |
| --- | --- |
| Login e sessao | `business_login_attempts_total{outcome}` |
| Cadastro | `business_signups_total{outcome}` |
| Compra e pagamento | `business_checkouts_started_total`, `business_orders_total{status}`, `business_payments_total{method,outcome}`, `business_order_value_total{currency}` |
| Busca e catalogo | `business_searches_total{has_results}` |
| Envio de arquivos | `business_uploads_total{outcome}` |
| Notificacoes | `business_notifications_total{channel,outcome}` |
| Outras | `business_<jornada>_total{outcome}` |

## Regras

- Nenhum atributo com dado pessoal ou sem limite: nada de usuario, e-mail, CPF, CNPJ, telefone, IP,
  cartao, id de pedido ou de sessao, nem valor por cliente. Cada atributo tem uma lista fechada de valores.
- O proxy HTTP tem limites: 4xx de regra de negocio (senha errada, cartao recusado) derruba a taxa.
  Por isso cada jornada tambem recebe o contador de negocio.
- `alert_hint` compara com a mesma hora da semana passada e e sugestao de **ticket**, nunca de pagina,
  ate o time validar com dados reais.
- Sem SLO aprovado, o artefato registra a lacuna "KPIs ainda nao ligados a SLOs".

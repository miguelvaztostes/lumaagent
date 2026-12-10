# ADR-0011: Guard de egress e cota por tenant

- Status: aceito
- Data: 2026-12-10

## Decisao

- Toda URL de conector passa por `luma.connectors.egress.check_destination` no construtor do
  cliente. Metadata de nuvem, link-local, multicast e enderecos nao especificados sao sempre
  recusados; loopback so com `allow_insecure_http` (laboratorio). Enderecos privados continuam
  permitidos porque o monitoramento do cliente costuma ser interno.
- O Tool Broker aplica `TenantQuota` logo depois do orcamento da investigacao. Negacao nova:
  `tenant_quota_exceeded`, registrada na auditoria.
- A contagem por investigacao no broker e limitada (10 mil investigacoes, LRU) para o worker
  continuo nao crescer sem limite.

## Consequencias

- Rebinding de DNS nao e coberto pelo guard; o piloto precisa de regra de saida de rede.
- A cota e por processo. Com varios workers o limite efetivo e multiplicado; cota distribuida fica
  para quando houver mais de um worker por tenant.

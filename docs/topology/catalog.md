# Topologia e mudancas - T14

`luma.knowledge.TopologyService` (migracao `0005`): catalogo de servicos, relacao
recurso-servico, dependencias e eventos de mudanca, tudo em PostgreSQL com RLS.

## Modelo

- `topology_services`: nome unico por tenant, dono e criticidade.
- `topology_service_resources`: recurso <-> servico com origem e validade (`valid_from`,
  `valid_to`).
- `topology_dependencies`: `calls`, `reads`, `writes`, `queues`, `runs_on`, com origem
  (`declared`, `imported`, `observed`, `inferred`) e validade. Sem auto-dependencia.
- `change_events`: deploy, config, infra, feature flag, manutencao; idempotente por
  `(tenant, source, source_change_id)`.

Todas as relacoes usam FK composta `(tenant_id, id)`: aresta, vinculo ou mudanca entre tenants e
impossivel no banco.

## Consultas

- `services_for_resource` e `neighborhood` (BFS ate profundidade 3, no maximo 50 servicos,
  direcao downstream/upstream/ambas, em um instante `at`). Relacoes inferidas so com
  `include_inferred=True`. O grafo apenas sugere recursos; qualquer consulta sobre eles passa pelo
  Tool Broker e pela politica do tenant.
- `changes_near` por servicos/recursos e janela (ate 100 eventos).

## Fontes de mudanca

`deployment_to_change` normaliza um aviso generico de deploy (schema fechado). Servico
desconhecido e rejeitado (nao cria catalogo a partir de entrada nao confiavel); titulo redigido.

## Lacunas

- Importadores de tags do Zabbix/Prometheus e relacoes observadas em traces.
- Exposicao como ferramentas `get_dependencies`/`list_changes` no Tool Broker.

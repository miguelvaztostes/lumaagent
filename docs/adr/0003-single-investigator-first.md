# ADR-0003: Investigador unico antes de multiagente

- Status: aceito
- Data: 2026-12-10

## Contexto

Agentes especializados podem reduzir contexto e paralelizar investigacoes complexas, mas aumentam
coordenacao, custo, superficie de ataque e dificuldade de avaliacao.

## Decisao

O MVP usa um investigador unico apoiado por componentes deterministas. Handoffs e especialistas
so serao adicionados depois que evals demonstrarem ganho por familia de incidente.

## Consequencias

- Trajetorias menores e mais faceis de reproduzir.
- Menor risco de comunicacao insegura entre agentes.
- A arquitetura preserva interfaces para evolucao sem assumir sua necessidade.


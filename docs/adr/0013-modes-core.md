# ADR-0013: Nucleo de modos, artefatos versionados e trilha de maturidade

- Status: aceito
- Data: 2026-12-10

## Contexto

A Luma passa a ser um agente com varios modos (diagnostico, descoberta, observabilidade tecnica
e de negocio, SLO, postmortem, automacao, CI/CD, IaC, prontidao). Todos compartilham tenant,
conectores, evidencia, modelo, revisor e workspace.

## Decisao

- `luma.modes.catalog` define os modos, os tipos de artefato que cada um pode produzir e a trilha
  de 10 etapas com o criterio de pronto de cada uma. Nenhum modo escreve fora da Luma.
- Sessao de trabalho (`work_sessions`) agrupa o trabalho de um modo, opcionalmente ligada a um
  servico da topologia.
- Artefatos sao versoes imutaveis (`artifact_versions`) com SHA-256, fontes e lacunas. O conteudo
  e limitado a 256 KiB, validado pelo tipo (JSON/YAML) e recusado se tiver segredo literal; o erro
  cita a regra e a linha, nunca o valor.
- Revisao a quatro olhos: aprovar ou rejeitar exige alguem diferente do autor, no servico e por
  `CHECK` no banco. Cada versao e revisada uma vez (compare-and-set).
- Etapa da trilha so fica `done` citando artefato aprovado do mesmo tenant; `not_applicable` exige
  justificativa.
- Entrega por download (`/v1/artifacts/{id}/download`). PR no repositorio do cliente fica para
  depois e passara pelo modo shadow e pelo Action Controller.

## Consequencias

- Tudo novo tem RLS e as mesmas regras de identidade do workspace.
- PyYAML passa a ser dependencia de runtime para validar artefatos YAML.

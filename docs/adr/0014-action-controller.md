# ADR-0014: Action Controller com catalogo fechado, quatro olhos e executor simulado

- Status: aceito
- Data: 2026-12-10

## Contexto

Investigar e agir sao separados (AGENTS.md). A Luma precisa de um caminho auditavel para
remediacao, sem dar ao modelo nenhuma permissao de escrita e sem executar nada real antes de
uma tarefa e autorizacao proprias.

## Decisao

- Catalogo fechado (`luma.actions.catalog`): `restart_service`, `scale_deployment`,
  `rollback_deployment`, `clear_old_files` e `toggle_feature_flag`, cada um com parametros
  tipados, risco e como desfazer. Acao fora do catalogo nao pode ser proposta.
- Plano com hash SHA-256 sobre versao do catalogo, tenant, plano, recurso, acao e parametros.
  Aprovar e executar exigem o mesmo hash: o que foi revisado e exatamente o que roda.
- Quatro olhos: quem propos nao aprova, no servico e por `CHECK` no banco.
- Prazos: proposta vale 30 minutos; aprovacao vale 15 minutos. Vencido, vira `expired`.
- Modo shadow (`flags.shadow` do runtime config) bloqueia a execucao e registra o bloqueio. Sem
  runtime config legivel, todo cliente e shadow (falha fechada).
- Uma execucao por recurso: indice unico parcial em `(tenant_id, resource_id)` com
  `state = 'executing'`.
- Dry-run na proposta, execucao e verificacao pelo executor; falha de verificacao vira
  `verify_failed` com a instrucao de desfazer. Nenhuma acao de compensacao automatica.
- Trilha de auditoria em `action_events` (proposto, aprovado, bloqueado, executando, resultado).
- **So existe o `SimulatedExecutor`**. Ele nao toca host nem API.

## Consequencias

- O fluxo completo pode ser testado no laboratorio sem risco.
- Um executor real exige nova tarefa, novo ADR, credenciais por cliente com menor privilegio,
  allowlist de recursos e ambientes, e continua atras deste mesmo fluxo.
- Plano preso em `executing` (processo morto no meio) bloqueia o recurso ate um operador marcar
  o plano como `failed` no banco; recuperacao automatica fica para o executor real.

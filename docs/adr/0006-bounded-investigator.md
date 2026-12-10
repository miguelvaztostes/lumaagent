# ADR-0006: Investigador unico, limitado e retomavel

- Status: aceito
- Data: 2026-12-10

## Decisao

- Maquina de estados `RECEIVED -> ENRICHING -> INVESTIGATING -> REVIEWING -> COMPLETED /
  INCONCLUSIVE / ESCALATED`; `CANCELLED` e `FAILED` sao terminais e alcancaveis de qualquer estado
  ativo. Concluidas podem reabrir para `ENRICHING`. Transicoes no banco sao compare-and-set, entao
  um cancelamento da API vence um worker em execucao.
- O modelo so propoe: ate 3 hipoteses (incluindo alternativa e falha de monitoramento), uma
  consulta discriminante por hipotese, avaliacoes e novas consultas. Schemas fechados; argumentos
  chegam como JSON em texto e sao validados pelo Tool Broker.
- O backend decide: referencias de evidencia inexistentes sao descartadas; `supported` sem
  evidencia utilizavel vira `inconclusive`; confianca e calculada (`probable` exige 2 evidencias
  `valid` e nenhuma refutacao; `confirmed` fica para revisao humana); estado final por regras
  (mais de uma hipotese sustentada ou orcamento/prazo sem conclusao -> `ESCALATED`; nada
  sustentado -> `INCONCLUSIVE`).
- Orcamentos: rodadas de modelo, tool calls (contadas pelo investigador e persistidas), tokens
  (guard) e prazo. Consultas repetidas (mesma ferramenta, recurso e argumentos) nao sao
  reexecutadas.
- Checkpoints a cada fase e rodada guardam resumo estruturado, IDs de evidencia, hipoteses,
  consultas pendentes e contadores; nunca o raciocinio do modelo. Um worker que cai retoma do
  ultimo checkpoint sem repetir consultas.

## Consequencias

- Falha do modelo (saida invalida, recusa, indisponibilidade) termina `INCONCLUSIVE` com
  limitacao registrada, nao `FAILED`. `FAILED` e reservado a erro interno.
- O revisor (T11) ainda vai validar valores, horarios e escopo das afirmacoes; aqui so ha a
  validacao estrutural de referencias.

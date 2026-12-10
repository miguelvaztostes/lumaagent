# Revisor - T11

`Reviewer.review(investigation, hypotheses, proposed_state, now=...)` valida a conclusao antes de
ela ser gravada ou exibida. Roda dentro do investigador (fase REVIEWING) quando configurado e
pode ser usado sobre dados persistidos.

## Bloqueios (rebaixam a hipotese para INCONCLUSIVE)

- Evidencia citada inexistente, de outra investigacao ou de outro tenant (busca sempre pelo store
  com escopo de tenant).
- Horario impossivel: coletada depois de agora/prazo, intervalo apos a coleta ou anterior ao
  limite de 31 dias.
- `supported` sem evidencia utilizavel; `refuted` sem evidencia contraria.
- Numero no texto da hipotese que nao aparece em nenhuma evidencia citada (valores das
  estatisticas ou do resumo, tolerancia de 0,5 ou 1%). Duracoes de janela ("15 min", "24 h") e
  identificadores (`web-01`, `p95`, UUIDs) sao ignorados.
- Confianca diferente da calculada (`probable` exige 2 evidencias `valid` e nenhuma refutacao;
  `confirmed` nunca vem da automacao): a confianca e ajustada para baixo.
- Estado final inconsistente com as hipoteses revisadas (ajustado; `ESCALATED` nunca e desfeito).

## Avisos (mostrados junto com o resultado)

- Evidencia contraria coexistindo com a sustentacao (mostrar ambas).
- Sustentacao apenas por evidencia desatualizada.

## Lacunas

- Unidades e conversoes ainda nao sao comparadas (ex.: ms vs s).
- Relevancia causal continua com revisao especializada humana.

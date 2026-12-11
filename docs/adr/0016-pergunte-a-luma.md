# ADR 0016 - Pergunte a Luma (pergunta livre sobre uma investigacao)

- Estado: aceito
- Data: 2026-12-11

## Decisao

`POST /v1/investigations/{id}/ask` responde a uma pergunta (3 a 500 caracteres) usando so as
evidencias e hipoteses daquela investigacao.

- Exige papel `viewer` no tenant da investigacao; outra organizacao recebe 404.
- Evidencias, hipoteses e lacunas vao ao modelo como blocos nao confiaveis; a pergunta e o unico
  texto da pessoa. O guarda do modelo redige segredos, aplica timeout e orcamento de 40 mil tokens
  por investigacao.
- A saida e um schema fechado (`answer`, `cited_evidence`, `inconclusive`). Ids citados que nao
  pertencem a investigacao sao descartados; resposta sem citacao valida volta como inconclusiva.
- Nada e executado, persistido ou concedido a partir da resposta. Acoes seguem pelo Action
  Controller com aprovacao de outra pessoa.
- Sem modelo configurado (provider fake), a rota responde 503 e o console avisa.

## Consequencias

O console mostra a resposta com as evidencias citadas como atalhos. Evidencias de metrica ganham
`statistics.sparkline` (ate 48 medias por intervalo, `null` em lacuna) para o grafico, sem migracao
porque `statistics` ja e JSONB.

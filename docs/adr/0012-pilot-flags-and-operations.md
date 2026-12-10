# ADR-0012: Flags por tenant, modo shadow e operacao do piloto

- Status: aceito
- Data: 2026-12-10

## Decisao

- `luma.json` ganha `flags` por tenant: `investigate` (o worker drena ou nao a fila do tenant) e
  `shadow` (padrao `true`). Tenant desconhecido conta como shadow.
- Invariante: toda funcao que escreve fora da Luma (ticket, chat, comunicado, remediacao) deve
  consultar `RuntimeConfig.is_shadow` e falhar fechada. Ate o gate G3 nao existe escrita externa.
- Logs da API e do worker sao JSON por linha com filtro de mascaramento de segredos (Bearer,
  `token=`, chaves `sk-`, senha em URL do Postgres) como ultima linha de defesa.
- `/ready` consulta o banco quando configurado e responde 503 sem detalhes quando ele falha.
- O piloto usa imagem com tag fixa, raiz somente leitura, `cap_drop: ALL`, `no-new-privileges`,
  limites de CPU e memoria e portas em loopback. Upgrade faz backup antes; rollback troca a
  imagem sem rodar migracao.

## Consequencias

- Mudar flags exige reiniciar o worker; nao ha recarga a quente.
- Reverter schema e manual, por restauracao de backup.

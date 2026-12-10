# ADR-0004: Ingestao por webhook assinado e idempotente

- Status: aceito
- Data: 2026-12-10

## Contexto

O Event Gateway recebe eventos de Zabbix e Alertmanager pela internet ou rede do cliente. O tenant
precisa sair da credencial da origem, nunca do payload. Entregas repetidas (retry da origem, replay
de atacante ou corrida entre workers) nao podem duplicar investigacoes.

## Decisao

- Cada origem e uma `Integration` cadastrada no tenant (`ingest_integrations`), endereçada por
  `POST /v1/ingest/{integration_id}`.
- A requisicao e autenticada por HMAC-SHA256 sobre `timestamp.nonce.body`, com tolerancia de 5
  minutos e nonce registrado por integracao. Nonce repetido com o mesmo corpo e replay inofensivo;
  com corpo diferente e conflito (409).
- O banco guarda apenas `secret_ref` (`env:LUMA_INGEST_SECRET_*`). O segredo e resolvido no servidor,
  com no minimo 32 bytes, e nunca vai para banco, log, trace ou modelo.
- Antes de conhecer o tenant, a transacao define `app.integration_id`; uma policy RLS de SELECT
  expoe somente aquela integracao ativa. Depois de validar a assinatura, a transacao define
  `app.tenant_id` e todo o resto segue o RLS normal.
- Schemas por origem sao fechados (`extra="forbid"`): um `tenant_id` no corpo e rejeitado.
- Dedup por `(tenant_id, source, source_event_id)` com `INSERT ... ON CONFLICT DO NOTHING`.
  Evento, investigacao inicial, job e nonce sao gravados na mesma transacao.
- Eventos de recuperacao sao registrados, mas nao abrem investigacao.
- Todas as falhas de autenticacao devolvem a mesma mensagem (401), sem revelar qual verificacao
  falhou.

## Consequencias

- Alertmanager nao assina webhooks nativamente; e preciso um relay assinador no lado do cliente
  ou uma decisao futura por outro mecanismo (mTLS ou token + nonce). Pendente de decisao.
- O cadastro de integracoes ainda e feito por repositorio; API administrativa fica para tarefa
  propria.
- Nonces expirados devem ser expurgados periodicamente (`purge_expired_nonces`).
- Nova migracao `20261210_0002`; a migracao publicada `0001` nao foi alterada.

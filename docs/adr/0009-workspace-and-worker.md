# ADR-0009: Workspace de investigacao e worker da fila

- Status: aceito
- Data: 2026-12-10

## Decisao

- Workspace e um read model sobre as tabelas existentes mais duas novas, ambas com RLS:
  `investigation_transitions` (cada mudanca de estado com ator e horario) e
  `investigation_feedback` (append-only). A timeline junta evento de origem, transicoes,
  evidencias e feedback em ordem temporal.
- Identidade: token bearer resolvido no servidor para `Principal(tenant, subject, roles)`. Apenas
  o SHA-256 do token e configurado. O tenant nunca vem da URL ou do corpo; ID de outro tenant
  responde 404, igual a ID inexistente. O registro de tokens e o mecanismo de laboratorio/piloto;
  OIDC entra atras do mesmo protocolo `Authenticator`.
- Papeis: `viewer` le; `responder` tambem cria investigacao manual, cancela e da feedback.
  O servico confere o papel de novo, alem da rota.
- Cancelamento usa o compare-and-set de estado: cancela uma vez, depois 409. Feedback so para
  investigacao terminal, com veredito e resultado fechados e texto livre redigido.
- Respostas trazem resumos, IDs e estados; nunca dados brutos de conectores nem raciocinio do
  modelo.
- UI minima servida pela API (HTML/CSS/JS estaticos) com CSP sem `unsafe-inline`; todo texto e
  inserido com `textContent`. Token fica em `sessionStorage` e as chamadas nao usam cookies.
- Worker: aluga um job por tenant (lease com `SKIP LOCKED`), conclui jobs de investigacoes
  terminais ou removidas, falha a investigacao depois de `max_attempts` e, se o runner cair, deixa
  a lease expirar para retomar do checkpoint. Metrica primaria vem do label `luma.metric` do
  evento, validado, e e so uma dica.

## Consequencias

- Feedback ainda nao alimenta avaliacao nem calibracao; fica registrado para isso.
- Sem OIDC, MFA e sessao de navegador por enquanto; o processo do worker (loop, sinais, lista de
  tenants) e o runner de producao com conectores reais ficam para a etapa de piloto.

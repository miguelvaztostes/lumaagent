# ADR 0015 - Encaixe do agente na plataforma Luma (luma-o11y)

- Estado: aceito
- Data: 2026-12-11

## Contexto

A Luma principal (repositorio `luma-o11y`, React + Fastify + Prisma + PostgreSQL) ja tem nucleo SaaS
(`core/`: organizacao, membros, cinco papeis, planos com feature keys, auditoria e RLS), integracao
Zabbix por empresa e ambiente e o Request Engine, que e o unico caminho de escrita no Zabbix, com
aprovacao humana. O agente SRE vai rodar dentro dessa plataforma. O que ja esta pronto na
luma-o11y nao sera alterado por este repositorio.

## Decisao

1. O agente continua como servico separado (Python) e nao duplica cadastro, acesso nem escrita.
2. Identidade visual: o console usa o logo oficial e os mesmos nomes e valores de tokens do
   `frontend/tailwind.config.ts` da luma-o11y (`--background`, `--surface`, `--panel`,
   `--border`, `--border-strong`, `--fg*`, `--brand-*`).
3. Encaixe na tela: `/workspace?embed=1` esconde marca, menu e usuario do console para que ele
   rode dentro do shell da Luma (iframe ou rota). A CSP do console continua `frame-ancestors 'none'`
   ate a origem do painel ser conhecida; liberar o embed exige trocar para a origem exata.
4. Papeis: as concessoes aceitam os papeis do core. Owner, Admin e Technician viram `responder`;
   Commercial vira `viewer`; CustomerViewer nao recebe nada ate o agente entender o escopo por
   cliente; papel desconhecido invalida a concessao. Falha fechada.
5. Contratos futuros, todos do lado da luma-o11y e fora deste repositorio, cada um exigindo
   aprovacao do time de la:
   - Identidade: token OIDC do mesmo Keycloak; o agente relera organizacao e papeis no core.
   - Tenant: `tenant_id` do agente = `CoreOrganization.id`; organizacao suspensa = somente leitura.
   - Planos: feature keys `agent.investigations`, `agent.actions` e `agent.modes`, nega por padrao.
   - Zabbix: endpoint interno somente leitura para a integracao ativa; o agente nunca ve o token.
   - Escrita: o executor do agente cria `AutomationRequest` assinada, com `idempotencyKey` igual ao
     hash do plano; aprovacao, Teams, retry e rollback ficam no Request Engine.

## Consequencias

- Ate esses contratos existirem, o agente segue com tokens Bearer de laboratorio e executor
  simulado. Nenhum codigo daqui chama a luma-o11y.
- Uma mudanca de token visual na luma-o11y deve ser copiada para `console.css`; o teste
  `test_console_uses_luma_panel_tokens_and_supports_embedding` fixa os valores atuais.

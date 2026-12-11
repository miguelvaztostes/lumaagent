# ADR 0018 - Diagnóstico de banco somente leitura por catálogo fechado

Status: aceito (T35)

## Contexto

Em incidentes o SRE quer saber se o banco está saturado: conexões, sessões bloqueadas, consultas
longas, deadlocks, replicação. Dar SQL ao modelo seria dar acesso a dados de negócio do cliente e
abrir espaço para injeção. AGENTS.md proíbe SQL livre.

## Decisão

- Novo conector `postgres` com a capacidade `query_diagnostic` e a ferramenta `query_diagnostic`,
  cujo único argumento é a **chave de um modelo do catálogo** (`connections`, `long_running`,
  `blocked_sessions`, `idle_in_transaction`, `database_stats`, `database_size`, `replication`).
- O catálogo só lê **visões de estatística do PostgreSQL** (`pg_stat_activity`,
  `pg_stat_database`, `pg_stat_replication`, `pg_settings`, `pg_database_size`). Nenhum modelo lê
  tabelas da aplicação, texto de consulta (`query`), usuário, IP ou nome de aplicação dos clientes.
  Só números agregados saem do conector.
- O nome do banco é o `external_id` do recurso, resolvido no servidor, validado por padrão e enviado
  como parâmetro ligado, nunca interpolado.
- Sessão defensiva: `default_transaction_read_only=on`, `statement_timeout` de 5 s,
  `lock_timeout` de 1 s, `application_name=luma-agent`, `connect_timeout` e TLS `require` (fora do
  laboratório). Cada consulta roda numa transação `READ ONLY` e termina em rollback.
- Fail closed: o conector **recusa** um usuário superusuário ou com `rolcreaterole`, `rolcreatedb`
  ou `rolreplication`. O usuário recomendado tem só `pg_monitor` e `CONNECT`.
- A senha fica fora do arquivo: a DSN não tem senha e `password_ref` aponta para
  `env:LUMA_CONNECTOR_SECRET_*`.
- MySQL/MariaDB seguem o mesmo contrato numa tarefa futura (`performance_schema`/`sys`).

## Consequências

O modelo pode pedir "quantas sessões bloqueadas há no banco X", mas nunca "o que tem na tabela Y".
Diagnóstico fora do catálogo vira pedido de produto, não argumento de ferramenta.

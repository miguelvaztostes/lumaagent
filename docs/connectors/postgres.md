# Conector PostgreSQL - diagnóstico só leitura (T35)

Responde perguntas de SRE sobre a saúde de um banco sem ler dados de negócio. Decisão em
[ADR 0018](../adr/0018-diagnostico-de-banco-somente-leitura.md).

## Catálogo

| Modelo                | O que devolve (só números)                                              |
|-----------------------|-------------------------------------------------------------------------|
| `connections`         | sessões ativas, ociosas, em transação, total e `max_connections`        |
| `long_running`        | consultas ativas há mais de 60 s e a maior duração                       |
| `blocked_sessions`    | sessões esperando lock e sessões bloqueadas                              |
| `idle_in_transaction` | sessões paradas em transação há mais de 60 s e a maior espera            |
| `database_stats`      | commits, rollbacks, deadlocks, conflitos, temporários, cache hit %       |
| `database_size`       | tamanho do banco em bytes                                               |
| `replication`         | réplicas conectadas e maior atraso de replay                             |

Nenhum modelo lê texto de consulta, usuário, IP, aplicação ou tabelas do cliente.

## Usuário só leitura (crie no banco do cliente)

```sql
CREATE ROLE luma_monitor LOGIN PASSWORD '<gere com openssl rand -hex 24>';
GRANT pg_monitor TO luma_monitor;
GRANT CONNECT ON DATABASE <banco> TO luma_monitor;
```

Não dê `SELECT` em tabelas, nem `SUPERUSER`, `CREATEDB`, `CREATEROLE`, `REPLICATION` ou
`BYPASSRLS`: a Luma **recusa** um usuário com qualquer um desses atributos. A senha vai numa
variável `LUMA_CONNECTOR_SECRET_*` do ambiente da Luma, nunca no arquivo de configuração nem no chat.

## Configuração (por cliente, em `luma.json`)

```json
"postgres": {
  "tenant_id": "<id do cliente>",
  "host": "db.interno.cliente",
  "user": "luma_monitor",
  "password_ref": "env:LUMA_CONNECTOR_SECRET_PG_CLIENTE",
  "health_database": "postgres",
  "sslmode": "verify-full"
}
```

Cada banco a diagnosticar é um recurso com `provider: "postgres"` e `external_id` igual ao nome do
banco. A sessão roda com `default_transaction_read_only=on`, `statement_timeout=5s`,
`lock_timeout=1s` e `application_name=luma-agent`, então aparece identificada no próprio banco.

No laboratório, `up.sh` cria `luma_monitor` no banco do Zabbix e a Luma já consegue diagnosticá-lo.

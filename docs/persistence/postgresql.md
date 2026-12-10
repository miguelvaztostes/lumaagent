# Persistencia PostgreSQL - T03

## Fronteiras

- Alembic usa uma identidade de migracao separada da identidade da aplicacao.
- A aplicacao usa role sem `SUPERUSER` e sem `BYPASSRLS`.
- Toda transacao chama `set_config('app.tenant_id', ..., true)`; o valor e local a transacao e nao
  vaza pelo pool.
- Todas as tabelas operacionais possuem RLS habilitado e forcado.
- Repositorios repetem a validacao de tenant antes de qualquer escrita.
- FKs compostas por `tenant_id` impedem associar recurso, investigacao e evidencia de clientes
  diferentes.

## Fila e retomada

`investigation_jobs` funciona como fila duravel inicial. O claim usa `FOR UPDATE SKIP LOCKED`, lease
com expiracao e contador de tentativas. O enqueue e idempotente por tenant+investigacao.

`investigation_checkpoints` grava snapshots estruturados com sequencia crescente. Um worker novo
recupera o checkpoint mais recente e pode retomar sem repetir efeitos externos.

## Teste local isolado

```powershell
docker compose -f deploy/compose.test.yml up -d
$env:LUMA_TEST_MIGRATION_DATABASE_URL='postgresql+psycopg://postgres:postgres@localhost:55432/luma_test'
$env:LUMA_TEST_DATABASE_URL='postgresql+psycopg://luma_test_app:luma_test_only@localhost:55432/luma_test'
.\.venv\Scripts\python scripts/prepare_test_database.py
.\.venv\Scripts\python -m pytest
```

O script recusa bancos cujo nome nao termine em `_test` e roles fora do prefixo `luma_test_`.
Credenciais acima sao descartaveis e exclusivas do container local.

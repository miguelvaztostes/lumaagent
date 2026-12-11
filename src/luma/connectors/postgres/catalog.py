"""Closed catalog of PostgreSQL diagnostics.

Every template reads statistics views only and returns one row of numbers. None reads application
tables, query text, user names, client addresses or application names. The database name is a bound
parameter (``%(datname)s``), never interpolated.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class DiagnosticTemplate:
    key: str
    description: str
    sql: str


_TEMPLATES = (
    DiagnosticTemplate(
        "connections",
        "Sessoes no banco por estado e limite de conexoes do servidor",
        """
        SELECT
          count(*) FILTER (WHERE state = 'active') AS active,
          count(*) FILTER (WHERE state = 'idle') AS idle,
          count(*) FILTER (WHERE state LIKE 'idle in transaction%%') AS idle_in_transaction,
          count(*) AS total,
          (SELECT setting::int FROM pg_settings WHERE name = 'max_connections') AS max_connections
        FROM pg_stat_activity
        WHERE datname = %(datname)s AND backend_type = 'client backend'
        """,
    ),
    DiagnosticTemplate(
        "long_running",
        "Consultas ativas ha mais de 60 s (so contagem e duracao, sem texto)",
        """
        SELECT
          count(*) AS over_60s,
          coalesce(max(extract(epoch FROM now() - query_start)), 0)::bigint AS max_seconds
        FROM pg_stat_activity
        WHERE datname = %(datname)s AND state = 'active' AND backend_type = 'client backend'
          AND query_start < now() - interval '60 seconds'
        """,
    ),
    DiagnosticTemplate(
        "blocked_sessions",
        "Sessoes esperando lock e sessoes bloqueadas por outras",
        """
        SELECT
          count(*) FILTER (WHERE wait_event_type = 'Lock') AS waiting_lock,
          count(*) FILTER (WHERE cardinality(pg_blocking_pids(pid)) > 0) AS blocked
        FROM pg_stat_activity
        WHERE datname = %(datname)s AND backend_type = 'client backend'
        """,
    ),
    DiagnosticTemplate(
        "idle_in_transaction",
        "Sessoes paradas dentro de transacao ha mais de 60 s",
        """
        SELECT
          count(*) AS over_60s,
          coalesce(max(extract(epoch FROM now() - state_change)), 0)::bigint AS max_seconds
        FROM pg_stat_activity
        WHERE datname = %(datname)s AND state LIKE 'idle in transaction%%'
          AND state_change < now() - interval '60 seconds'
        """,
    ),
    DiagnosticTemplate(
        "database_stats",
        "Commits, rollbacks, deadlocks, conflitos, temporarios e taxa de cache desde o reset",
        """
        SELECT
          xact_commit, xact_rollback, deadlocks, conflicts, temp_files, temp_bytes,
          round(100.0 * blks_hit / nullif(blks_hit + blks_read, 0), 2) AS cache_hit_pct,
          extract(epoch FROM now() - stats_reset)::bigint AS seconds_since_reset
        FROM pg_stat_database
        WHERE datname = %(datname)s
        """,
    ),
    DiagnosticTemplate(
        "database_size",
        "Tamanho do banco em bytes",
        "SELECT pg_database_size(%(datname)s) AS bytes",
    ),
    DiagnosticTemplate(
        "replication",
        "Replicas conectadas e maior atraso de replay (servidor)",
        """
        SELECT
          count(*) AS replicas,
          coalesce(max(extract(epoch FROM replay_lag)), 0)::numeric(12, 3) AS max_replay_lag_s
        FROM pg_stat_replication
        """,
    ),
)

DIAGNOSTIC_CATALOG: dict[str, DiagnosticTemplate] = {t.key: t for t in _TEMPLATES}

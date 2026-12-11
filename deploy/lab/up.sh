#!/usr/bin/env bash
# Sobe o laboratorio Luma + Zabbix 7 numa VM de teste. Rode como root (ou com sudo) em deploy/lab.
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -f .env ]]; then
  echo "Falta o arquivo .env. Copie .env.example para .env e preencha antes." >&2
  exit 1
fi
chmod 600 .env
mkdir -p state
chown 10001:10001 state
chmod 700 state
# Token de /metrics para o Prometheus (arquivo montado como secret, fora do Git)
METRICS_TOKEN="$(grep -E '^LUMA_METRICS_TOKEN=' .env | cut -d= -f2-)"
if [[ ${#METRICS_TOKEN} -lt 32 ]]; then
  echo "LUMA_METRICS_TOKEN no .env precisa de 32+ caracteres (openssl rand -hex 32)." >&2
  exit 1
fi
umask 077; printf '%s' "$METRICS_TOKEN" > state/metrics_token; chmod 444 state/metrics_token; umask 022

compose() { docker compose --profile setup "$@"; }

echo "1/4 Construindo a imagem da Luma"
compose build luma-migrate

echo "2/4 Subindo Zabbix e banco da Luma"
compose up -d --wait zabbix-db zabbix-server zabbix-web zabbix-agent luma-db

echo "3/4 Configurando o Zabbix (host, trigger, usuario somente leitura, webhook)"
compose run --rm zabbix-setup

echo "3b/4 Criando no banco do Zabbix o usuario luma_monitor (so pg_monitor, sem acesso a tabelas)"
PG_MONITOR_PASSWORD="$(grep -E '^LUMA_CONNECTOR_SECRET_PG_LAB=' .env | cut -d= -f2-)"
if [[ ${#PG_MONITOR_PASSWORD} -lt 24 ]]; then
  echo "LUMA_CONNECTOR_SECRET_PG_LAB no .env precisa de 24+ caracteres (openssl rand -hex 24)." >&2
  exit 1
fi
compose exec -T zabbix-db psql -q -v ON_ERROR_STOP=1 -U zabbix -d zabbix \
  -v pw="$PG_MONITOR_PASSWORD" >/dev/null <<'SQL'
SELECT 'CREATE ROLE luma_monitor LOGIN'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'luma_monitor') \gexec
ALTER ROLE luma_monitor WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'pw';
GRANT pg_monitor TO luma_monitor;
REVOKE ALL ON SCHEMA public FROM luma_monitor;
SQL

echo "4/4 Migrando, criando o tenant e subindo API e worker"
compose up -d --force-recreate luma-api luma-worker prometheus grafana
compose ps

cat <<'MSG'

Pronto. Da sua maquina, abra o tunel:
  ssh -N -L 8000:127.0.0.1:8000 -L 8080:127.0.0.1:8080 -L 3000:127.0.0.1:3000 usuario@IP_DA_VM
Workspace da Luma: http://localhost:8000/workspace  (token = LUMA_WORKSPACE_TOKEN do .env)
Zabbix:            http://localhost:8080            (Admin / ZBX_ADMIN_NEW_PASSWORD)
Grafana:           http://localhost:3000            (admin / GRAFANA_ADMIN_PASSWORD), painel "Luma · Agente SRE"
Para gerar um incidente de CPU: ./stress.sh 5
MSG

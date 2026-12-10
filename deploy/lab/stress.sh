#!/usr/bin/env bash
# Gera carga de CPU no agente do laboratorio por N minutos (padrao 5) para disparar o trigger.
set -euo pipefail
cd "$(dirname "$0")"
minutes="${1:-5}"
[[ "$minutes" =~ ^[0-9]+$ ]] && (( minutes >= 1 && minutes <= 30 )) || { echo "use 1 a 30 minutos" >&2; exit 1; }
echo "Carga de CPU por ${minutes} min no zabbix-agent"
docker compose exec -d zabbix-agent sh -c \
  "for i in 1 2 3 4; do timeout $((minutes * 60)) sh -c 'while :; do :; done' & done; wait"

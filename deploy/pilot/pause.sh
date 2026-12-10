#!/usr/bin/env bash
# Parada de emergencia: para o worker (nenhuma investigacao nova roda; a fila e preservada).
# A ingestao continua aceitando alertas. Para retomar: docker compose start luma-worker
set -euo pipefail
cd "$(dirname "$0")"
docker compose stop luma-worker
echo "worker parado. Fila preservada."

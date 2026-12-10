#!/usr/bin/env bash
# Upgrade para uma nova imagem: backup, migracao, recria API e worker, confere /ready.
# Uso: ./upgrade.sh luma-agent:NOVA_TAG
set -euo pipefail
cd "$(dirname "$0")"
new="${1:?informe a nova imagem, ex.: luma-agent:2026.12.11}"
current="$(grep -E '^LUMA_IMAGE=' .env | cut -d= -f2-)"
echo "imagem atual: $current -> nova: $new"
./backup.sh
echo "$current" > state/previous_image
sed -i "s|^LUMA_IMAGE=.*|LUMA_IMAGE=$new|" .env
docker compose up -d --force-recreate luma-api luma-worker
for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8000/ready > /dev/null; then echo "upgrade ok"; exit 0; fi
  sleep 2
done
echo "a API nao ficou pronta; rode ./rollback.sh" >&2
exit 1

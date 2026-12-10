#!/usr/bin/env bash
# Backup consistente do banco da Luma (pg_dump formato custom). Rode antes de todo upgrade.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p backups && chmod 700 backups
file="backups/luma-$(date -u +%Y%m%dT%H%M%SZ).dump"
docker compose exec -T luma-db pg_dump -U postgres -d luma -Fc -f "/$file"
docker compose exec -T luma-db pg_restore --list "/$file" > /dev/null
echo "backup ok: $file"

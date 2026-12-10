#!/usr/bin/env bash
# Volta para a imagem anterior. O schema do banco so e revertido manualmente (ver runbook).
set -euo pipefail
cd "$(dirname "$0")"
previous="$(cat state/previous_image 2>/dev/null || true)"
[[ -n "$previous" ]] || { echo "nao ha imagem anterior registrada" >&2; exit 1; }
sed -i "s|^LUMA_IMAGE=.*|LUMA_IMAGE=$previous|" .env
docker compose up -d --force-recreate --no-deps luma-api luma-worker
echo "rollback para $previous feito. Confira: curl -fsS http://127.0.0.1:8000/ready"

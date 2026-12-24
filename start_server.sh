#!/usr/bin/env bash
# Manual dev launcher. Production on this host is managed by systemd (bioforge.service);
# do not run both against the same port. Copy deploy/.env.example to .env and fill in real values.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

if [ -f "$ROOT/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  . "$ROOT/.env"
  set +a
fi

# Unset proxy variables that interfere with local connections
unset ALL_PROXY all_proxy HTTP_PROXY HTTPS_PROXY http_proxy https_proxy FTP_PROXY ftp_proxy
export NO_PROXY="${NO_PROXY:-localhost,127.0.0.0/8,::1,127.0.0.1}"

: "${DATABASE_URL:?Set DATABASE_URL in .env or the environment before starting}"
export DATABASE_URL
export BIOFORGE_REQUIRE_AUTH="${BIOFORGE_REQUIRE_AUTH:-1}"
export BIOFORGE_LITERATURE_DB="${BIOFORGE_LITERATURE_DB:-/data/bioforge-literature/bioforge_literature.db}"
export BIOFORGE_OLLAMA_URL="${BIOFORGE_OLLAMA_URL:-http://127.0.0.1:11434}"
export BIOFORGE_RAG_EXTERNAL="${BIOFORGE_RAG_EXTERNAL:-0}"
export BIOFORGE_RAG_LLM="${BIOFORGE_RAG_LLM:-auto}"
export BIOFORGE_HOST="${BIOFORGE_HOST:-0.0.0.0}"
export BIOFORGE_PORT="${BIOFORGE_PORT:-8010}"
mkdir -p "$ROOT/logs"

nohup env PYTHONPATH="$ROOT/backend" python3 -m uvicorn backend.app_v3:app \
  --host "$BIOFORGE_HOST" --port "$BIOFORGE_PORT" \
  >> "$ROOT/logs/bioforge.log" 2>&1 &
echo "Server started with PID: $!"
sleep 3
curl --noproxy '*' -fsS "http://127.0.0.1:${BIOFORGE_PORT}/api/health"
echo ""

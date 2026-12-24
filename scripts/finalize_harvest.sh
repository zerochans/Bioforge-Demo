#!/usr/bin/env bash
# Wait for the 1M harvest to finish, then sync SQLite -> PostgreSQL once.
set -u
cd "$(dirname "$0")/.."
ROOT="${BIOFORGE_LITERATURE_ROOT:-/data/bioforge-literature}"
DB="$ROOT/bioforge_literature.db"
TARGET="${BIOFORGE_LITERATURE_TARGET:-1012046}"
LOG="$PWD/logs/finalize_1m.log"

export BIOFORGE_LITERATURE_DB="$DB"
if [ -f "$PWD/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  . "$PWD/.env"
  set +a
fi
: "${DATABASE_URL:?Set DATABASE_URL in .env or the environment before running the sync}"

echo "[finalize] $(date -Is) waiting for $TARGET papers in $DB" >> "$LOG"
while true; do
  papers=$(python3 - "$DB" <<'PY'
import sqlite3, sys
from pathlib import Path
p = Path(sys.argv[1])
try:
    conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=10)
    print(conn.execute("SELECT count(*) FROM papers").fetchone()[0])
except Exception:
    print(0)
PY
)
  echo "[finalize] $(date -Is) papers=$papers target=$TARGET" >> "$LOG"
  if [ "$papers" -ge "$TARGET" ]; then
    break
  fi
  sleep 300
done

echo "[finalize] target reached; stopping harvest processes" >> "$LOG"
pkill -f "run_harvest_1m.sh" 2>/dev/null || true
pkill -f "harvest_1m.py" 2>/dev/null || true
sleep 3

echo "[finalize] $(date -Is) starting PostgreSQL sync" >> "$LOG"
code=1
for attempt in 1 2 3; do
  python3 scripts/sync_postgres.py >> "$LOG" 2>&1
  code=$?
  echo "[finalize] $(date -Is) sync attempt=$attempt exit=$code" >> "$LOG"
  [ "$code" -eq 0 ] && break
  sleep 60
done
echo "[finalize] $(date -Is) sync final exit=$code" >> "$LOG"

docker exec bioforge-restore-db-1 psql -U bioforge -d bioforge -c \
  "SELECT count(*) AS literature_records FROM literature_records;" >> "$LOG" 2>&1 || true
echo "[finalize] done" >> "$LOG"

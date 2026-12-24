#!/usr/bin/env bash
# Keep the 1M literature harvest alive across crashes/timeouts.
set -u
cd "$(dirname "$0")/.."
ROOT="${BIOFORGE_LITERATURE_ROOT:-/data/bioforge-literature}"
TARGET="${BIOFORGE_LITERATURE_TARGET:-1012046}"
LOG="$PWD/logs/harvest_1m.log"
mkdir -p "$ROOT" "$PWD/logs"

while true; do
  python3 scripts/harvest_1m.py --root "$ROOT" --target "$TARGET" --page-size 1000 --delay 0.5 >> "$LOG" 2>&1
  code=$?
  papers=$(python3 - "$ROOT" <<'PY'
import sqlite3, sys
from pathlib import Path
p = Path(sys.argv[1]) / "bioforge_literature.db"
try:
    conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    print(conn.execute("SELECT count(*) FROM papers").fetchone()[0])
except Exception:
    print(0)
PY
)
  echo "[supervisor] $(date -Is) exit=$code papers=$papers target=$TARGET" >> "$LOG"
  if [ "$papers" -ge "$TARGET" ]; then
    echo "[supervisor] target reached, stopping" >> "$LOG"
    break
  fi
  sleep 60
done

#!/usr/bin/env bash
# Read-only local demonstration. Never calls optimizer or writes to frozen runs.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-8765}"
if ! [[ "$PORT" =~ ^[0-9]+$ ]] || ((PORT < 1024 || PORT > 65535)); then
  echo 'Usage: bash scripts/start_defense_ui.sh [port 1024..65535]' >&2
  exit 2
fi
[[ -s "$ROOT/defense-ui/index.html" && -s "$ROOT/defense-ui/data.js" ]] || { echo 'Demo files missing' >&2; exit 2; }
cd "$ROOT/defense-ui"
printf 'RC2 read-only UI: http://127.0.0.1:%s/\n' "$PORT"
printf 'Open the URL from a browser INSIDE the same Ubuntu VM. Stop with Ctrl+C.\n'
exec python3 -m http.server "$PORT" --bind 127.0.0.1

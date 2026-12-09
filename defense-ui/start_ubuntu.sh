#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if command -v xdg-open >/dev/null 2>&1; then
  xdg-open "$HERE/index.html"
else
  echo "Відкрийте index.html у браузері або запустіть:"
  echo "cd '$HERE' && python3 -m http.server 8765 --bind 127.0.0.1"
fi

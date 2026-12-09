#!/usr/bin/env bash
# Short live demonstration; does not touch any experiment input or result.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [[ -f .venv/bin/activate ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi
mkdir -p defense-live
python -m mhbo_warehouse plan examples/three_robots.scenario.json \
  --algorithm B \
  --output defense-live/baseline.plan.json \
  --report defense-live/baseline.report.json
python -m mhbo_warehouse examples/three_robots.scenario.json defense-live/baseline.plan.json

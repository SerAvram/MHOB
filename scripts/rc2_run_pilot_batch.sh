#!/usr/bin/env bash
# Executes exactly one resumable algorithm triple. Never runs the full pilot implicitly.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
source .venv/bin/activate
mkdir -p rc2-evidence
python -m mhbo_warehouse.experiments run --out runs/rc2-pilot --max-runs 3
python -m mhbo_warehouse.experiments audit --out runs/rc2-pilot
# Incomplete pilot has documented PARTIAL_PASS; it MUST NOT be used for freeze.
python tools/prevm_coverage_gate.py --out runs/rc2-pilot --allow-incomplete \
  --report-json rc2-evidence/partial_coverage.json

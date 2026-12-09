#!/usr/bin/env bash
# Verifies RC2 and prepares the immutable full-factorial pilot; DOES NOT run it.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
source .venv/bin/activate
mkdir -p rc2-evidence
python -m pytest -q | tee rc2-evidence/regression.log
python tools/rc2_protocol.py validate --report-json rc2-evidence/preregistration.json
if [[ ! -f runs/rc2-pilot/manifest.json ]]; then
  python -m mhbo_warehouse.experiments prepare --config experiments/configs/rc2_pilot_UNFROZEN.json --out runs/rc2-pilot
else
  echo 'Existing rc2-pilot manifest: preserving frozen inputs; resuming is allowed only with unchanged source.'
fi
python -m mhbo_warehouse.experiments audit --out runs/rc2-pilot | tee rc2-evidence/preparation_audit.log
python -m mhbo_warehouse.experiments inspect-scenarios --out runs/rc2-pilot > rc2-evidence/scenarios.json
python tools/summarize_scenario_diagnostics_v061.py rc2-evidence/scenarios.json | tee rc2-evidence/scenario_summary.txt
printf 'RC2 PILOT PREPARED. Inspect diagnostics and run in batches with --max-runs 3. No freeze performed.\n'

#!/usr/bin/env bash
# Deliberately manual: requires a human-authored review decision note.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [[ $# -lt 1 ]] || [[ ${#1} -lt 20 ]]; then
  echo 'Usage: scripts/rc2_freeze_after_review.sh "Detailed decision note >=20 characters"' >&2
  exit 2
fi
source .venv/bin/activate
mkdir -p rc2-evidence
if [[ -e experiments/configs/rc2_main_FROZEN.json ]]; then
  echo 'Refusing to overwrite an existing frozen main config.' >&2
  exit 2
fi
python tools/rc2_protocol.py pilot-gate --out runs/rc2-pilot --report-json rc2-evidence/pilot_gate.json
python -m mhbo_warehouse.experiments freeze \
  --pilot runs/rc2-pilot \
  --main-config experiments/configs/rc2_main_TEMPLATE_UNFROZEN.json \
  --out experiments/configs/rc2_main_FROZEN.json \
  --decision-note "$*"
printf 'RC2 MAIN CONFIG FROZEN. Verify its digest and do not edit after main prepare.\n'

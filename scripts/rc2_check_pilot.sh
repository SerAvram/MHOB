#!/usr/bin/env bash
# Audits the full pilot and blocks freeze if operator readiness fails.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
source .venv/bin/activate
mkdir -p rc2-evidence
python -m mhbo_warehouse.experiments audit --out runs/rc2-pilot | tee rc2-evidence/pilot_audit.log
python -m mhbo_warehouse.experiments analyze --out runs/rc2-pilot | tee rc2-evidence/pilot_analysis.log
python tools/rc2_protocol.py pilot-gate --out runs/rc2-pilot --report-json rc2-evidence/pilot_gate.json | tee rc2-evidence/pilot_gate.log
printf 'RC2 PILOT TECHNICAL PASS. Human review required before a separate freeze decision.\n'

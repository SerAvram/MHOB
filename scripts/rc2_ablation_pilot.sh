#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p ablation-evidence
python -m pytest -q tests/ablation
python tools/rc2_ablation.py prepare --main runs/rc2-main --out runs/rc2-ablation
python tools/rc2_ablation.py run --main runs/rc2-main --out runs/rc2-ablation --stage pilot \
  2>&1 | tee -a ablation-evidence/ablation-pilot.log
python tools/rc2_ablation.py audit --main runs/rc2-main --out runs/rc2-ablation --stage pilot \
  | tee ablation-evidence/ablation-pilot-audit.log

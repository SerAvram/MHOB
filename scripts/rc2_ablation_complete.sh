#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p ablation-evidence
python tools/rc2_ablation.py run --main runs/rc2-main --out runs/rc2-ablation --stage all \
  2>&1 | tee -a ablation-evidence/ablation-all.log
python tools/rc2_ablation.py audit --main runs/rc2-main --out runs/rc2-ablation --stage all \
  | tee ablation-evidence/ablation-all-audit.log
python tools/rc2_ablation.py bundle --main runs/rc2-main --out runs/rc2-ablation \
  --stage all --zip RC2_ABLATION_EVIDENCE.zip

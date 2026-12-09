#!/usr/bin/env bash
# Independent acceptance for exact-state research candidate.
# Run from any directory; creates NEW venv and experiment inputs, never modifies old data.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p vm-validation
if ! command -v python3.12 >/dev/null 2>&1; then
  echo 'ERROR: Python 3.12 is required for the independent VM check' >&2
  exit 2
fi
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]' | tee vm-validation/install.log
python -m pytest -q | tee vm-validation/pytest.log
if [[ ! -f runs/prevm-grid8-acceptance/manifest.json ]]; then
  python -m mhbo_warehouse.experiments prepare \
    --config calibration/grid8_coverage_provisional.json \
    --out runs/prevm-grid8-acceptance | tee vm-validation/prepare.log
else
  echo 'Existing manifest found: resume without regenerating snapshots' | tee vm-validation/prepare.log
fi
python -m mhbo_warehouse.experiments inspect-scenarios \
  --out runs/prevm-grid8-acceptance > vm-validation/scenarios.json
python -m mhbo_warehouse.experiments run \
  --out runs/prevm-grid8-acceptance --max-runs 3 | tee vm-validation/run.log
python -m mhbo_warehouse.experiments audit \
  --out runs/prevm-grid8-acceptance | tee vm-validation/audit.log
python -m mhbo_warehouse.experiments analyze \
  --out runs/prevm-grid8-acceptance | tee vm-validation/analyze.log
set +e
python tools/prevm_coverage_gate.py \
  --out runs/prevm-grid8-acceptance \
  --report-json vm-validation/operator_coverage.json | tee vm-validation/coverage.log
coverage_rc=${PIPESTATUS[0]}
set -e
python - <<'PY'
from pathlib import Path
import zipfile
root=Path('runs/prevm-grid8-acceptance'); extra=Path('vm-validation')
with zipfile.ZipFile(extra/'VM_EVIDENCE.zip','w',compression=zipfile.ZIP_DEFLATED) as z:
    for base in (root,extra):
        for file in sorted(base.rglob('*')):
            if file.is_file() and file.name!='VM_EVIDENCE.zip':
                z.write(file,arcname=str(file))
print('Evidence: vm-validation/VM_EVIDENCE.zip')
PY
if ((coverage_rc)); then
  echo 'TECHNICAL ACCEPTANCE BLOCKED: operator coverage gate failed. Evidence has been saved.' >&2
  exit "$coverage_rc"
fi
printf 'TECHNICAL ACCEPTANCE PASS. Freeze is not automatic; see PRE_VM_READINESS_UA.md\n'

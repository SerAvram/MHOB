#!/usr/bin/env bash
# Evidence-only packaging. Preserves input bytes, does not alter experiment records.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
source .venv/bin/activate
python - <<'PY'
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
import hashlib
base=Path('runs/rc2-pilot')
if not (base/'manifest.json').is_file():
    raise SystemExit('Pilot manifest missing')
target=Path('rc2-evidence/RC2_PILOT_EVIDENCE.zip')
target.parent.mkdir(parents=True,exist_ok=True)
with ZipFile(target,'w',ZIP_DEFLATED,compresslevel=6) as archive:
    for root in (base,Path('rc2-evidence')):
        for p in sorted(root.rglob('*')):
            if p.is_file() and p.resolve()!=target.resolve():
                archive.write(p,p.as_posix())
sha=hashlib.sha256(target.read_bytes()).hexdigest()
print(f'Evidence: {target} ({target.stat().st_size} bytes)')
print('SHA-256:',sha)
PY

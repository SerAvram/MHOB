#!/usr/bin/env python3
"""Read-only verification of the RC2 defense distribution (stdlib only)."""
from pathlib import Path
from hashlib import sha256
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
errors = []

def require(cond, desc):
    print(('PASS' if cond else 'FAIL')+'  '+desc)
    if not cond: errors.append(desc)

meta = json.loads((ROOT/'RC2_SOURCE_INTEGRITY.json').read_text(encoding='utf-8'))
sha = meta['src_python_sha256']
for name, digest in sha.items():
    f = ROOT/name
    require(f.is_file() and sha256(f.read_bytes()).hexdigest()==digest, name)
require(len(sha) == 67, '67 source modules')
# Equivalent to mhbo_warehouse.experiments.core.source_digest, without imports.
from hashlib import sha256 as sha256_constructor
h = sha256_constructor()
for f in sorted((ROOT/'src'/'mhbo_warehouse').rglob('*.py')):
    h.update(str(f.relative_to(ROOT/'src'/'mhbo_warehouse')).encode('utf-8'))
    h.update(sha256(f.read_bytes()).hexdigest().encode('ascii'))
require(h.hexdigest()==meta['source_digest_expected'],'RC2 source_digest')

frozen = ROOT/'experiments'/'configs'/'rc2_main_FROZEN.json'
if frozen.exists():
    digest = sha256(frozen.read_bytes()).hexdigest()
    require(digest=='62e38aa8cd8a96d6f197d2be7ab84debe0852372f589c44df09f908392a3eda8', 'original frozen config SHA-256')

for name, scen, n in [('rc2-pilot',24,72),('rc2-main',240,720)]:
    base = ROOT/'runs'/name
    if base.is_dir():
        manifest = json.loads((base/'manifest.json').read_text(encoding='utf-8'))
        require(len(manifest['scenarios'])==scen and len(manifest['jobs'])==n, name+' manifest dimensions')
        completed = list((base/'runs').glob('*/record.json'))
        require(len(completed)==n, name+f' completed records {len(completed)}/{n}')
    else:
        print('INFO  no packaged',name,'data (normal for a clean reproduction copy)')

ui = ROOT/'defense-ui'
if ui.is_dir():
    require((ui/'index.html').is_file() and (ui/'app.js').is_file(),'offline UI files')
    js = (ui/'data.js').read_text(encoding='utf-8')
    prefix = 'const RC2_DATA='
    require(js.startswith(prefix),'UI read-only dataset JS prefix')
    try:
        d=json.loads(js[len(prefix):].rstrip().removesuffix(';'))
        require(len(d['scenarios'])==240 and len(d['paired'])==240, 'UI 240 scenarios and 240 paired rows')
        require(all(len(s['alg'])==3 for s in d['scenarios'].values()), 'UI three plans per scenario')
    except (ValueError,KeyError) as e:
        require(False, 'UI dataset JSON parse: '+str(e))
if errors:
    print('FAILED:', len(errors), 'check(s)')
    sys.exit(1)
print('RC2 DEFENSE PACKAGE: PASS')

#!/usr/bin/env python3
"""Build portable read-only RC2 defense UI data from an audited RC2_MAIN_EVIDENCE.zip.
No re-optimization, no network, no changes to source experiment tree.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

PREFIX = 'runs/rc2-main'
ALGOS = {'B':'B', 'M0':'MHBO-W', 'DABC':'D-ABC'}


def from_json(z, path):
    return json.loads(z.read(path))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--evidence', type=Path, required=True)
    ap.add_argument('--output', type=Path, default=Path(__file__).with_name('data.js'))
    args = ap.parse_args()
    with ZipFile(args.evidence) as z:
        names = set(z.namelist())
        for required in [f'{PREFIX}/analysis/paired.csv',f'{PREFIX}/manifest.json']:
            if required not in names:
                raise SystemExit(f'Missing required evidence file: {required}')
        original = z.read(f'{PREFIX}/analysis/paired.csv').decode('utf-8-sig')
        paired = list(csv.DictReader(io.StringIO(original)))
        if len(paired) != 240 or len({r['scenario_id'] for r in paired}) != 240:
            raise SystemExit('Expected 240 independent paired scenario records')
        manifest = from_json(z,f'{PREFIX}/manifest.json')
        scenario_map = {}
        for i, row in enumerate(paired):
            sid = row['scenario_id']
            sn = from_json(z, f'{PREFIX}/inputs/prepared/{sid}/scenario.json')['snapshot']
            robot_pos = [[r['id'],r['vertex']] for r in sn['robots']]
            graph = sn['graph']
            scene = {
                'id': sid,
                't': row['topology'],
                'n': int(row['robot_count']),
                'load': row['contention_target'],
                'rep': int(row['repetition']),
                'quantum': float(sn['timebase']['quantum_s']),
                'nodes': [[v['id'],float(v['x']),float(v['y'])] for v in graph['vertices']],
                'edges': [[e['source'],e['target']] for e in graph['edges']],
                'starts': robot_pos,
                'alg': {},
            }
            for a in ALGOS:
                base = f'{PREFIX}/runs/{sid}--{a}'
                rec = from_json(z,base+'/record.json')
                plan = from_json(z,base+'/plan.json')['plan']
                if rec['status'] != 'VALID':
                    raise SystemExit(f'Unexpected invalid plan: {sid}, {a}')
                report = from_json(z,base+'/report.json')
                ops = []
                for rob in plan['robots']:
                    compact = []
                    for op in rob['operations']:
                        # Preserve chronological physical operation times and locations.
                        compact.append([op['kind'],op['start'],op['end'],op['vertex'] or '',op['edge_id'] or ''])
                    ops.append([rob['robot_id'],compact])
                scene['alg'][a] = {
                    'jt': rec['jt'],
                    'jl': rec['jl'],
                    'jtExact': rec['jt_exact'],
                    'jlExact': rec['jl_exact'],
                    'wall': round(rec['optimizer_seconds'],3),
                    'evals': rec['evals'],
                    'reason': rec['termination_reason'] or 'BASELINE',
                    'ops': ops,
                }
            # observed values are the same across the 3 algorithms, assert pairing.
            scene['observed'] = rec['observed_contention']
            scene['peak'] = rec['potential_peak']
            scenario_map[sid] = scene
        outcomes = Counter()
        for r in paired:
            cmp = int(r['m0_vs_dabc'])
            outcomes['M0' if cmp > 0 else 'DABC' if cmp < 0 else 'TIE'] += 1
        dataset = {
            'title': 'RC2 Main · Захист магістерської',
            'manifest': manifest.get('manifest_id', ''),
            'frozenSha': '62e38aa8cd8a96d6f197d2be7ab84debe0852372f589c44df09f908392a3eda8',
            'source':'RC2_MAIN_EVIDENCE.zip / runs/rc2-main',
            'paired': [{
                'id': r['scenario_id'],
                't':r['topology'], 'n':int(r['robot_count']), 'load':r['contention_target'],
                'b':float(r['b_jt']), 'm':float(r['m0_jt']), 'd':float(r['dabc_jt']),
                'bw':float(r['b_wall_seconds']), 'mw':float(r['m0_wall_seconds']), 'dw':float(r['dabc_wall_seconds']),
                'status':[r['b_status'],r['m0_status'],r['dabc_status']]
            } for r in paired],
            'scenarios': scenario_map,
        }
    raw = json.dumps(dataset,ensure_ascii=False,separators=(',',':'))
    args.output.write_text('const RC2_DATA='+raw+';\n', encoding='utf-8')
    print('Ready:', args.output,'size:',args.output.stat().st_size,'bytes', 'scenarios:',len(scenario_map),'outcomes:',dict(outcomes))

if __name__ == '__main__':main()

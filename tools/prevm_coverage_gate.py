"""Audit frozen paired runs, including search depth—not just plan validity.

This script NEVER edits experiment inputs or manifests. Exit status 0 denotes
an independently auditable preflight, not algorithmic superiority.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from calibration_support_v062 import _report
from mhbo_warehouse.experiments.core import load_records

ALGOS = {'B','M0','D-ABC'}


def assess(manifest, report, *, require_full_matrix=True):
    failures=[]
    jobs=manifest['jobs']
    planned=defaultdict(set)
    for j in jobs:
        planned[j['scenario_id']].add(j['algorithm'])
    for sid, names in planned.items():
        if names != ALGOS:
            failures.append(f'{sid}: non-paired algorithm set {sorted(names)}')
    by_scenario=defaultdict(dict)
    for row in report['rows']:
        sid=row['scenario_id'];a=row['algorithm']
        if a in by_scenario[sid]: failures.append(f'{sid}: duplicated {a}')
        by_scenario[sid][a]=row
        if row['status']!='VALID': failures.append(f'{sid}/{a}: {row["status"]}')
        if row['model_valid_not_search_complete']:
            failures.append(f'{sid}/{a}: model VALID but depth={row["depth"]}')
        if a in ('M0','D-ABC'):
            if row['depth']!='OPERATOR_COVERAGE_OBSERVED':
                failures.append(f'{sid}/{a}: depth={row["depth"]}')
            if (row.get('initial_valid_evals') or 0) < (row['initial_required'] or 0):
                failures.append(f'{sid}/{a}: fewer VALID initialization EVALs than population target')
    if require_full_matrix:
        for sid,names in planned.items():
            observed=set(by_scenario[sid])
            if observed!=ALGOS:
                failures.append(f'{sid}: missing records for {sorted(ALGOS-observed)}')
    return failures


def main(argv=None):
    p=argparse.ArgumentParser()
    p.add_argument('--project',default='.')
    p.add_argument('--out',required=True)
    p.add_argument('--report-json',required=True)
    p.add_argument('--allow-incomplete',action='store_true',help='Diagnostic only: permits missing jobs, but does not waive depth gates for completed ones')
    a=p.parse_args(argv)
    root=Path(a.project).resolve();out=Path(a.out).resolve()
    m,records=load_records(root,out)  # verifies hashes and source digest
    report=_report(out,m,records)
    problems=assess(m,report,require_full_matrix=not a.allow_incomplete)
    status=('BLOCKED' if problems else ('PARTIAL_PASS' if a.allow_incomplete and len(records)<len(m['jobs']) else 'PASS'))
    info={'status':status,'manifest_id':m['manifest_id'],'source_digest':m['source_digest'],
          'completed':len(records),'planned':len(m['jobs']),'depth_counts':dict(Counter(r['depth'] for r in report['rows'])),
          'problems':problems,'rows':report['rows'],
          'scope':'technical operator coverage only; not a test of statistical superiority'}
    target=Path(a.report_json).resolve()
    if target==out/'manifest.json' or target.is_relative_to(out/'inputs'):
        p.error('Cannot overwrite frozen inputs')
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(info,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(f'{status}: {len(records)}/{len(m["jobs"])} records; {len(problems)} blockers. Report: {target}')
    for issue in problems[:30]: print(' -',issue)
    return 0 if not problems else 1

if __name__=='__main__':
    sys.exit(main())

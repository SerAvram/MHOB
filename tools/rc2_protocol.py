"""RC2 preregistered configuration, budget and coverage gate (no core changes).

The gate is intentionally stricter for a calibration pilot than for an analysis
of a main series. A failed pilot remains part of the record and is NOT removed.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
import json
import math
import sys

from mhbo_warehouse.experiments.core import (
    ALGORITHMS, digest, load_records, read_json, source_digest,
)
from mhbo_warehouse.experiments.scaled import validate_scaled, matrix
from calibration_support_v062 import _report
from prevm_coverage_gate import assess

FAMILIES = ('bottleneck', 'grid', 'bypass', 'multi_zone')
SIZES = (4, 8, 12)
REGIMES = ('medium', 'high')
BUDGET_KEYS = ('k_max','r_max','max_evals','max_checks','max_reservations',
               'max_labels','max_live_labels','max_alternatives',
               'validator_checks','validator_reservations',
               'deadline_seconds','timeout_seconds','decoder_limits',
               'mhbo_config','abc_config','preparation')
EXPECTED_BUDGET = {
    'max_evals':36,'max_checks':300_000_000,'max_reservations':35_000_000,
    'max_labels':500_000,'max_live_labels':120_000,'max_alternatives':10_000_000,
    'deadline_seconds':600,'timeout_seconds':635,'k_max':8,'r_max':1,
}
EXPECTED_LOCAL = {'checks':40_000_000,'labels':250_000,
                  'alternatives':2_000_000,'timing_labels':140_000,
                  'timing_alternatives':1_000_000,'validator_checks':3_000_000}
EXPECTED_INIT = 16
EXPECTED_EVALS = 36


def check_configs(pilot: dict, main: dict, actual_digest: str | None = None) -> list[str]:
    problems=[]
    for label, c in [('pilot',pilot),('main',main)]:
        candidate=deepcopy(c)
        # Native validator requires an already signed freeze for main; this is a
        # pre-freeze config, hence validate its structure as phase=pilot only.
        candidate['phase']='pilot'
        candidate.pop('freeze',None)
        try:
            validate_scaled(candidate)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            problems.append(f'{label}: native schema validation failed: {exc}')
        if c.get('schema_version') != 2:
            problems.append(f'{label}: schema_version must be 2')
        if c.get('phase') != label:
            problems.append(f'{label}: phase must be {label}')
        if label=='main' and c.get('freeze'):
            problems.append('main: preregistration must not contain a fake/old freeze')
        expected = {(family,n,regime) for family in FAMILIES for n in SIZES for regime in REGIMES}
        observed = {(g.get('family'),n,regime) for g in c.get('generators',[])
                    for n in g.get('robot_counts',[]) for regime in c.get('contention_targets',[])}
        if observed != expected:
            problems.append(f'{label}: incomplete/extra factorial matrix')
        if any(g.get('design') != 'controlled_v1' for g in c.get('generators',[])):
            problems.append(f'{label}: all topologies must use controlled_v1')
        if c.get('contention_targets') != list(REGIMES):
            problems.append(f'{label}: contention_targets must be [medium,high] (mission-load, not measured contention)')
        if c.get('replicates') != (1 if label=='pilot' else 10):
            problems.append(f'{label}: replicate count differs from preregistered design')
        for key,value in EXPECTED_BUDGET.items():
            if c.get(key)!=value:
                problems.append(f'{label}: {key} differs from RC2 budget')
        if c.get('decoder_limits') != EXPECTED_LOCAL:
            problems.append(f'{label}: local decoder limits changed')
        for algorithm, key, size in (('M0','mhbo_config','p_max'),('D-ABC','abc_config','n_sources')):
            cfg=c.get(key,{})
            if cfg.get('e_init') != EXPECTED_INIT or cfg.get(size) != 4:
                problems.append(f'{label}: {algorithm} initialization budget/population is inconsistent')
        if c.get('max_evals') != EXPECTED_EVALS:
            problems.append(f'{label}: max_evals differs')
        if c.get('r_max') != c.get('mhbo_config',{}).get('r_max') or c.get('r_max') != c.get('abc_config',{}).get('r_max'):
            problems.append(f'{label}: shared repair budget mismatch')
    for key in BUDGET_KEYS + ('generators','contention_targets'):
        if pilot.get(key)!=main.get(key):
            problems.append(f'pilot/main: {key} differs')
    bases=[pilot.get('scenario_seed_base'),pilot.get('optimizer_seed_base'),
           main.get('scenario_seed_base'),main.get('optimizer_seed_base')]
    if bases != [13001,13002,14001,14002] or len(set(bases))!=4:
        problems.append('Seed namespaces must be pilot=13001/13002, main=14001/14002')
    # In contrast to source_digest, this digest covers preregistration as a document.
    if actual_digest is not None and (not isinstance(actual_digest,str) or len(actual_digest)!=64):
        problems.append('Source digest invalid')
    try:
        ps={x['scenario_seed'] for x in matrix(pilot)}
        ms={x['scenario_seed'] for x in matrix(main)}
        if ps & ms:
            problems.append('Pilot/main scenario seeds overlap')
        if len(ps)!=24 or len(ms)!=240:
            problems.append('Scenario matrix size mismatch')
        po={x['optimizer_seed'] for x in matrix(pilot)}
        mo={x['optimizer_seed'] for x in matrix(main)}
        if po & mo:
            problems.append('Pilot/main optimizer seeds overlap')
    except (TypeError, KeyError, ValueError) as exc:
        problems.append(f'Seed verification failed: {exc}')
    return problems


def pilot_gate(project: Path, outdir: Path, pilot: dict, main: dict) -> dict:
    problems=check_configs(pilot,main,source_digest(project))
    manifest,records=load_records(project,outdir)
    if manifest.get('phase')!='pilot':
        problems.append('Experiment manifest is not pilot')
    if manifest.get('config')!=pilot:
        problems.append('Pilot manifest configuration differs from preregistered file')
    report=_report(outdir,manifest,records)
    problems.extend(assess(manifest,report,require_full_matrix=True))
    if len(records)!=len(manifest.get('jobs',[])):
        problems.append('Pilot is incomplete')
    if len(manifest.get('scenarios',[]))!=24 or len(manifest.get('jobs',[]))!=72:
        problems.append('Pilot must have 24 scenarios and 72 algorithm runs')
    scenarios=manifest['scenarios']
    bad_preps=[s['scenario_id'] for s in scenarios if s.get('preparation_status')!='VALID']
    if bad_preps:
        problems.append(f'Non-VALID preparations: {len(bad_preps)}')
    # Pair identity is established by a shared scenario/catalog in the manifest,
    # not merely by the optimizer's choice of a reported scenario_id.
    for s in scenarios:
        if s.get('scenario') is None or s.get('catalog') is None:
            problems.append(f'{s["scenario_id"]}: missing immutable prepared input')
    rows=report['rows']
    anomalies=[]
    for r in rows:
        if isinstance(r.get('eval_attempts'),int) and r['eval_attempts']>pilot['max_evals']:
            problems.append(f'{r["id"]}: EVAL exceeded max_evals')
        for field,limit in [('resource_checks','max_checks'),('reservations','max_reservations'),
                            ('alternatives','max_alternatives')]:
            value=r.get(field)
            if value is not None and value>pilot[limit]:
                problems.append(f'{r["id"]}: exceeded {limit}')
        if r.get('status')!='VALID':
            anomalies.append({'id':r['id'],'status':r.get('status')})
    return {'status':'PASS' if not problems else 'BLOCKED',
            'manifest_id':manifest['manifest_id'],'source_digest':manifest['source_digest'],
            'completed':len(records),'planned':len(manifest['jobs']),
            'prepared_valid':len(scenarios)-len(bad_preps),'prepared_total':len(scenarios),
            'depth_counts':dict(Counter(r['depth'] for r in rows)),
            'termination_counts':dict(Counter(f'{r["algorithm"]}:{r["termination_reason"]}' for r in rows)),
            'observed_contention_counts':dict(Counter(s.get('observed_contention','unknown') for s in scenarios)),
            'target_mismatch_count':sum(bool(s.get('target_mismatch')) for s in scenarios),
            'problems':problems, 'run_anomalies':anomalies,
            'preregistration':{'pilot_config_digest':digest(pilot),'main_template_digest':digest(main)},
            'note':'PASS is operator readiness only. Never interpret as superiority, never drop failed pilot scenarios.'}


def write_report(path: Path, report: dict) -> None:
    path=path.resolve()
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8')


def main(argv=None):
    p=argparse.ArgumentParser(description='RC2 preregistration and pilot technical acceptance gate')
    p.add_argument('command',choices=('validate','pilot-gate'))
    p.add_argument('--project',default='.')
    p.add_argument('--pilot-config',default='experiments/configs/rc2_pilot_UNFROZEN.json')
    p.add_argument('--main-config',default='experiments/configs/rc2_main_TEMPLATE_UNFROZEN.json')
    p.add_argument('--out',help='Existing pilot experiment directory (required for pilot-gate)')
    p.add_argument('--report-json',help='Optional JSON report path')
    a=p.parse_args(argv)
    project=Path(a.project).resolve()
    try:
        pilot=read_json(project/a.pilot_config)
        main=read_json(project/a.main_config)
        if a.command=='validate':
            issues=check_configs(pilot,main,source_digest(project))
            report={'status':'PASS' if not issues else 'BLOCKED',
                    'checks':'preregistration structure, paired budget, scenario matrix, disjoint seeds',
                    'source_digest':source_digest(project),'pilot_config_digest':digest(pilot),
                    'main_template_digest':digest(main),'pilot_snapshots':24,'pilot_runs':72,
                    'main_snapshots':240,'main_runs':720,'problems':issues}
        else:
            if not a.out:
                p.error('pilot-gate requires --out')
            report=pilot_gate(project,Path(a.out).resolve(),pilot,main)
        if a.report_json:
            output=Path(a.report_json).resolve()
            if a.out and (output==Path(a.out).resolve()/'manifest.json' or output.is_relative_to(Path(a.out).resolve()/'inputs')):
                p.error('Cannot overwrite frozen manifest/inputs')
            write_report(output,report)
        print(f"RC2 {a.command}: {report['status']}; {len(report['problems'])} issue(s)")
        for issue in report['problems'][:20]:
            print(' -',issue)
        return 0 if report['status']=='PASS' else 1
    except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:
        print('RC2 ERROR:',str(exc),file=sys.stderr)
        return 2


if __name__=='__main__':
    sys.exit(main())

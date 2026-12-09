"""Preregistered RC2 post-run statistics with failures retained.

Primary endpoint: lexicographic feasible-first paired M0 versus D-ABC,
pooled across an exactly balanced 4*3*2 factorial design. Ties are recorded;
exact sign test conditions on discordant pairs. No causal superiority claim.
"""
from __future__ import annotations
import argparse
from collections import Counter,defaultdict
from pathlib import Path
import json
import random
import statistics
import sys

from mhbo_warehouse.experiments.core import load_records
from mhbo_warehouse.experiments.stats import compare,exact_sign_p
from rc2_protocol import FAMILIES,SIZES,REGIMES,write_report

PAIRS=(('M0','D-ABC'),('M0','B'),('D-ABC','B'))


def holm_adjust(p_values: list[float]) -> list[float]:
    """Holm step-down familywise adjustment; ties retain original order."""
    n=len(p_values)
    if n==0:return []
    order=sorted(range(n),key=lambda i:(p_values[i],i))
    adjusted=[0.0]*n
    prev=0.0
    for rank, index in enumerate(order):
        prev=max(prev,min(1.0,p_values[index]*(n-rank)))
        adjusted[index]=prev
    return adjusted


def outcomes_for(records, scenarios, a, b):
    lookup={(r['scenario_id'],r['algorithm']):r for r in records}
    groups=defaultdict(list)
    for sc in scenarios:
        sid=sc['scenario_id']
        if (sid,a) not in lookup or (sid,b) not in lookup:
            raise ValueError(f'Missing pair {sid}: {a}/{b}')
        key=(sc['topology'],sc['robot_count'],sc['contention_target'])
        ra,rb=lookup[sid,a],lookup[sid,b]
        groups[key].append((compare(ra,rb),ra,rb))
    return groups


def stats_for(group):
    values=[o for o,_,_ in group]
    w=values.count(1);loss=values.count(-1)
    both=[(a['jt']-b['jt']) for _,a,b in group if a.get('feasible') and b.get('feasible')]
    return {'pairs':len(values),'a_wins':w,'b_wins':loss,'ties':values.count(0),
            'both_valid':len(both),'exact_two_sided_sign_p':exact_sign_p(w,loss),
            'mean_delta_JT_seconds_both_valid_only':statistics.mean(both) if both else None,
            'note':'Sign outcomes include feasibility; conditional JT differences exclude failures and are descriptive only.'}


def balanced_stratified_bootstrap(groups, seed=20261030, iterations=2000):
    """Mean per-stratum JT difference, conditional on both valid; balanced blocks."""
    rng=random.Random(seed)
    keys=sorted(groups)
    by={key:[a['jt']-b['jt'] for _,a,b in groups[key] if a.get('feasible') and b.get('feasible')] for key in keys}
    # Don't interpolate missing outcomes into a success-only quality estimate.
    if any(not values for values in by.values()):
        return {'status':'INSUFFICIENT_BOTH_VALID_PAIRS','ci95':[None,None], 'n_strata_with_pairs':sum(bool(v) for v in by.values())}
    draws=[]
    for _ in range(iterations):
        means=[sum(arr[rng.randrange(len(arr))] for __ in arr)/len(arr) for arr in by.values()]
        draws.append(statistics.mean(means))
    draws.sort()
    return {'status':'DESCRIPTIVE_CONDITIONAL','mean_delta_JT_seconds':statistics.mean(statistics.mean(v) for v in by.values()),
            'ci95':[draws[int(.025*iterations)],draws[int(.975*iterations)]],
            'n_strata_with_pairs':len(by),'warning':'Conditional on both algorithms VALID: excludes failures; do not interpret as unconditional superiority.'}


def calculate(manifest,records):
    if manifest.get('schema_version')!=2 or manifest.get('phase')!='main':
        raise ValueError('RC2 full analysis requires schema-v2 main series')
    if not manifest.get('config',{}).get('freeze'):
        raise ValueError('Main series lacks a signed pilot freeze')
    if len(manifest['scenarios'])!=240 or len(manifest['jobs'])!=720 or len(records)!=720:
        raise ValueError('Main series incomplete or invalid size (240 scenarios/720 jobs required)')
    if len({s['scenario_id'] for s in manifest['scenarios']})!=240:
        raise ValueError('Duplicate scenarios')
    prepared_failures=[s['scenario_id'] for s in manifest['scenarios'] if s['preparation_status']!='VALID']
    # Failures are reported and kept, never silently dropped.
    by_id={(r['scenario_id'],r['algorithm']):r for r in records}
    if len(by_id)!=len(records):raise ValueError('Duplicated scenario/algorithm records')
    if any((s['scenario_id'],a) not in by_id for s in manifest['scenarios'] for a in ('B','M0','D-ABC')):
        raise ValueError('Some planned algorithm records missing')
    primary={};strata=[];pvalues=[]
    for aa,bb in PAIRS:
        groups=outcomes_for(records,manifest['scenarios'],aa,bb)
        if len(groups)!=24 or any(len(v)!=10 for v in groups.values()):
            raise ValueError('Unbalanced / incomplete factorial strata')
        flat=[triple for key in sorted(groups) for triple in groups[key]]
        result=stats_for(flat)
        result['comparison']=f'{aa}_vs_{bb}'
        result['balanced_conditional_JT_bootstrap']=balanced_stratified_bootstrap(groups)
        primary[result['comparison']]=result
        pvalues.append(result['exact_two_sided_sign_p'])
        pv=[]; groupstats=[]
        for (top,n,load),group in sorted(groups.items()):
            one=stats_for(group)
            one.update(topology=top,robot_count=n,mission_load_regime=load,comparison=result['comparison'])
            groupstats.append(one);pv.append(one['exact_two_sided_sign_p'])
        adj=holm_adjust(pv)
        for item,q in zip(groupstats,adj):
            item['holm_within_comparison_24_strata']=q
        strata.extend(groupstats)
    adj_global=holm_adjust(pvalues)
    for result,adjusted in zip(primary.values(),adj_global):
        result['holm_across_3_global_comparisons']=adjusted
    failure=Counter(f'{r["algorithm"]}:{r["status"]}' for r in records)
    termination=Counter(f'{r["algorithm"]}:{r.get("termination_reason")}' for r in records)
    return {'status':'COMPLETE_DESCRIPTIVE','preregistered_primary':'M0_vs_D-ABC',
            'manifest_id':manifest['manifest_id'],'source_digest':manifest['source_digest'],
            'pilot_manifest_id':manifest['config']['freeze']['pilot_manifest_id'],
            'planned_scenarios':240,'completed_scenarios':240,'planned_runs':720,'completed_runs':len(records),
            'preparation_failures':prepared_failures,'status_counts':dict(failure),
            'termination_counts':dict(termination),
            'global_comparisons':primary,'stratified_comparisons':strata,
            'observed_contention_counts':dict(Counter(s.get('observed_contention','unknown') for s in manifest['scenarios'])),
            'target_mismatch_count':sum(bool(s.get('target_mismatch')) for s in manifest['scenarios']),
            'limitations':['Fixed-snapshot planning, not physical/online robots.',
                           'Regime medium/high describes mission load, not guaranteed temporal resource contention.',
                           'Sign-test ties discarded from the test statistic but preserved in results.',
                           'Conventional p-values rely on paired sign assumptions; they do not establish causal superiority.',
                           'Conditional JT bootstrap excludes invalid pairs; report feasibility and complete paired sign outcomes.',
                           'Stratum-level inference has low power at n=10.'],
            'format_version':'rc2-statistics-v1'}


def main(argv=None):
    p=argparse.ArgumentParser()
    p.add_argument('--project',default='.')
    p.add_argument('--out',required=True)
    p.add_argument('--report-json')
    a=p.parse_args(argv)
    root=Path(a.project).resolve();out=Path(a.out).resolve()
    try:
        manifest,records=load_records(root,out)
        result=calculate(manifest,records)
        output=Path(a.report_json).resolve() if a.report_json else out/'analysis'/'rc2_preregistered_statistics.json'
        if output == out/'manifest.json' or output.is_relative_to(out/'inputs'):
            p.error('Cannot overwrite immutable inputs')
        write_report(output,result)
        print(f'RC2 MAIN ANALYSIS: COMPLETE ({len(records)} records), report={output}')
        return 0
    except (ValueError,KeyError,OSError,TypeError) as exc:
        print('RC2 MAIN ANALYSIS BLOCKED:',str(exc),file=sys.stderr)
        return 2

if __name__=='__main__':
    sys.exit(main())

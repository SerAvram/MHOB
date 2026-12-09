"""Analysis includes all failures; quality differences use only paired valid runs.

The primary comparison uses lexicographic feasibility then (JT, JL), with
an exact two-sided sign test. All intervals are descriptive, not superiority claims.
"""
from __future__ import annotations

import csv
from math import comb, sqrt
from pathlib import Path
import random
import statistics

from .core import ALGORITHMS, atomic_json, load_records


def exact_sign_p(wins: int, losses: int) -> float:
    n = wins + losses
    if not n:
        return 1.0
    k = min(wins, losses)
    # Probability of <=k out of n fair Bernoulli trials, two-sided.
    return min(1.0, 2.0 * sum(comb(n, j) for j in range(k+1)) / (2 ** n))


def wilson(success, n, z=1.96):
    if n == 0:
        return (None, None)
    p = success/n
    den = 1+z*z/n
    mid = (p+z*z/(2*n))/den
    margin = z*sqrt((p*(1-p)+z*z/(4*n))/n)/den
    return [max(0,mid-margin), min(1,mid+margin)]


def paired_bootstrap(values, seed, iterations=2000):
    if not values:
        return {'mean':None,'ci95':[None,None],'n':0}
    rng = random.Random(seed)
    n = len(values)
    means = [sum(values[rng.randrange(n)] for _ in range(n))/n for _ in range(iterations)]
    means.sort()
    return dict(mean=statistics.mean(values), ci95=[means[int(.025*iterations)], means[min(iterations-1,int(.975*iterations))]], n=n)


def compare(a,b):
    """A vs B: +1 A wins, -1 B wins, 0 tie (including both failures)."""
    if a['feasible'] != b['feasible']:
        return 1 if a['feasible'] else -1
    if not a['feasible']:
        return 0
    from fractions import Fraction
    from decimal import Decimal
    left=(Fraction(a.get('jt_exact') or str(a['jt'])),Decimal(a.get('jl_exact') or str(a['jl'])))
    right=(Fraction(b.get('jt_exact') or str(b['jt'])),Decimal(b.get('jl_exact') or str(b['jl'])))
    return (right>left) - (right<left)


def _write_csv(path,records,keys):
    path.parent.mkdir(parents=True,exist_ok=True)
    # Regenerable derived output; atomically replace after writing temp.
    temp=path.with_name(path.name+'.tmp')
    with temp.open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=keys,extrasaction='ignore')
        w.writeheader()
        w.writerows(records)
    temp.replace(path)


def analyze(project,outdir):
    outdir=Path(outdir).resolve()
    m,records=load_records(project,outdir)
    if m['schema_version']==2:
        from .scaled_stats import analyze_scaled
        return analyze_scaled(project,outdir)
    rlookup={(r['scenario_id'],r['algorithm']):r for r in records}
    all_cols=['id','scenario_id','topology','level','robot_count','repetition','seed','algorithm','status','reported_status','feasible','termination_reason','error','jt','jl','jt_exact','jl_exact','wait_seconds','makespan_seconds','deliveries','planned_operations','wall_seconds','optimizer_seconds','evals','decodes','resource_checks','reservations','labels','peak_live_labels','duplicate_genotypes','catalog_id','expected_catalog_id','run_id']
    _write_csv(outdir/'analysis'/'runs.csv',records,all_cols)
    pairs=[]
    for scenario in m['scenarios']:
        sid=scenario['scenario_id']
        if all((sid,k) in rlookup for k in ALGORITHMS):
            row={'scenario_id':sid,'topology':scenario['topology'],'level':scenario['level'],'robot_count':scenario['robot_count'],'repetition':scenario['repetition'],'seed':scenario['optimizer_seed']}
            for alg in ALGORITHMS:
                r=rlookup[(sid,alg)]; prefix=alg.replace('-','').lower()
                for k in ('status','feasible','jt','jl','jt_exact','jl_exact','wait_seconds','wall_seconds','evals','resource_checks'):
                    row[f'{prefix}_{k}']=r.get(k)
            row['m0_vs_dabc']=compare(rlookup[(sid,'M0')],rlookup[(sid,'D-ABC')])
            pairs.append(row)
    _write_csv(outdir/'analysis'/'paired.csv',pairs,list(pairs[0]) if pairs else ['scenario_id'])
    overview={}
    for alg in ALGORITHMS:
        ours=[r for r in records if r['algorithm']==alg]
        valid=[r for r in ours if r['feasible']]
        overview[alg]={'n_completed':len(ours),'n_feasible':len(valid),'feasibility_fraction':len(valid)/len(ours) if ours else None,
                       'feasibility_wilson95':wilson(len(valid),len(ours)),
                       'jt_mean_success_only':statistics.mean(r['jt'] for r in valid) if valid else None,
                       'wall_seconds_mean':statistics.mean(r['wall_seconds'] for r in ours) if ours else None,
                       'evals_mean':statistics.mean(r['evals'] for r in ours) if ours else None,
                       'checks_mean':statistics.mean(r['resource_checks'] for r in ours) if ours else None}
    comparisons={}
    for aa, bb in [('M0','D-ABC'),('M0','B'),('D-ABC','B')]:
        aligned=[(rlookup[(s['scenario_id'],aa)],rlookup[(s['scenario_id'],bb)]) for s in m['scenarios'] if (s['scenario_id'],aa) in rlookup and (s['scenario_id'],bb) in rlookup]
        outcomes=[compare(a,b) for a,b in aligned]
        paired_quality=[a['jt']-b['jt'] for a,b in aligned if a['feasible'] and b['feasible']]
        wins=outcomes.count(1); losses=outcomes.count(-1)
        comparisons[f'{aa}_vs_{bb}']={'pairs':len(aligned),'a_wins':wins,'b_wins':losses,'ties':outcomes.count(0),
                                     'win_definition':'feasible beats failure; otherwise lexicographic JT then JL; both failed = tie',
                                     'exact_two_sided_sign_p':exact_sign_p(wins,losses),
                                     'paired_jt_difference_seconds_only_when_both_valid':paired_bootstrap(paired_quality,42042),
                                     'critical_note':'JT subset excludes failures and must NOT stand alone as a performance comparison'}
    strata=[]
    for topology,level in sorted({(sc['topology'],sc['level']) for sc in m['scenarios']}):
        relevant=[sc for sc in m['scenarios'] if (sc['topology'],sc['level'])==(topology,level)]
        for alg in ALGORITHMS:
            sample=[rlookup[(sc['scenario_id'],alg)] for sc in relevant if (sc['scenario_id'],alg) in rlookup]
            strata.append(dict(topology=topology,level=level,algorithm=alg,
                               finished=len(sample),planned=len(relevant),
                               valid=sum(r['feasible'] for r in sample),
                               success_fraction=sum(r['feasible'] for r in sample)/len(sample) if sample else None,
                               jt_mean_success_only=statistics.mean(r['jt'] for r in sample if r['feasible']) if any(r['feasible'] for r in sample) else None))
    _write_csv(outdir/'analysis'/'by_topology_load.csv',strata,
               ['topology','level','algorithm','finished','planned','valid','success_fraction','jt_mean_success_only'])
    pending=len(m['jobs'])-len(records)
    result={'manifest_id':m['manifest_id'],'phase':m['phase'],'total_planned_runs':len(m['jobs']),'finished_runs':len(records),'pending_runs':pending,
            'incomplete':pending>0,'descriptive_statistics':overview,'stratified_statistics':strata,'paired_comparisons':comparisons,
            'interpretation':'Descriptive paired fixed-snapshot planning. No online delays, no physical robot experiments. Do not claim superiority from pilot/smoke.'}
    atomic_json(outdir/'analysis'/'summary.json',result)
    return result

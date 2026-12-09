"""Schema-v2 analysis: compare only within topology/count/target strata."""
from pathlib import Path
import statistics
from .core import load_records, atomic_json, ALGORITHMS
from .scaled import DIAGNOSTIC_FIELDS,COST_FIELDS
from .stats import _write_csv,compare,paired_bootstrap,exact_sign_p


def analyze_scaled(project,outdir):
    outdir=Path(outdir); m,records=load_records(project,outdir)
    lookup={(r['scenario_id'],r['algorithm']):r for r in records}
    all_cols=['id','scenario_id','topology','robot_count','repetition','seed','algorithm','status','preparation_status','feasible','reported_status','termination_reason','error','jt','jl','jt_exact','jl_exact','wall_seconds','optimizer_seconds','evals','decodes','resource_checks','reservations','labels','peak_live_labels','catalog_id','expected_catalog_id','scenario_sha256','catalog_sha256','run_id','wait_seconds','makespan_seconds']+list(DIAGNOSTIC_FIELDS+COST_FIELDS)
    _write_csv(outdir/'analysis/runs.csv',records,all_cols)
    _write_csv(outdir/'analysis/scenarios.csv',m['scenarios'],['scenario_id','topology','robot_count','repetition','preparation_status','preparation_error','scenario','catalog','catalog_id']+list(DIAGNOSTIC_FIELDS+COST_FIELDS))
    strata=[]; comparisons=[]; pairs=[]
    keys=sorted({(s['topology'],s['robot_count'],s['contention_target']) for s in m['scenarios']})
    for topology,count,target in keys:
        group=[s for s in m['scenarios'] if (s['topology'],s['robot_count'],s['contention_target'])==(topology,count,target)]
        meta=dict(topology=topology,robot_count=count,contention_target=target)
        for alg in ALGORITHMS:
            sample=[lookup[(s['scenario_id'],alg)] for s in group if (s['scenario_id'],alg) in lookup]
            valid=[r for r in sample if r['feasible']]
            strata.append(dict(**meta,algorithm=alg,planned=len(group),finished=len(sample),valid=len(valid),success_fraction=len(valid)/len(sample) if sample else None,jt_mean_success_only=statistics.mean(r['jt'] for r in valid) if valid else None))
        for aa,bb in [('M0','D-ABC'),('M0','B'),('D-ABC','B')]:
            aligned=[(lookup[(s['scenario_id'],aa)],lookup[(s['scenario_id'],bb)]) for s in group if (s['scenario_id'],aa) in lookup and (s['scenario_id'],bb) in lookup]
            outcomes=[compare(a,b) for a,b in aligned]; wins=outcomes.count(1);losses=outcomes.count(-1)
            difference=[a['jt']-b['jt'] for a,b in aligned if a['feasible'] and b['feasible']]
            comparisons.append(dict(**meta,comparison=aa+'_vs_'+bb,pairs=len(aligned),a_wins=wins,b_wins=losses,ties=outcomes.count(0),exact_two_sided_sign_p=exact_sign_p(wins,losses),paired_jt_difference_seconds_only_when_both_valid=paired_bootstrap(difference,42042)))
    for s in m['scenarios']:
        sid=s['scenario_id']
        if all((sid,a) in lookup for a in ALGORITHMS):
            row={k:s[k] for k in ('scenario_id','topology','robot_count','contention_target','repetition')}
            for a in ALGORITHMS:
                for field in ('status','feasible','jt','jl','jt_exact','jl_exact','wall_seconds','evals'):
                    row[a.replace('-','').lower()+'_'+field]=lookup[(sid,a)].get(field)
            row['m0_vs_dabc']=compare(lookup[(sid,'M0')],lookup[(sid,'D-ABC')]);pairs.append(row)
    _write_csv(outdir/'analysis/paired.csv',pairs,list(pairs[0]) if pairs else ['scenario_id'])
    _write_csv(outdir/'analysis/by_topology_load.csv',strata,list(strata[0]))
    _write_csv(outdir/'analysis/paired_by_stratum.csv',comparisons,[k for k in comparisons[0] if k!='paired_jt_difference_seconds_only_when_both_valid'])
    result=dict(manifest_id=m['manifest_id'],phase=m['phase'],total_planned_runs=len(m['jobs']),finished_runs=len(records),pending_runs=len(m['jobs'])-len(records),incomplete=len(records)!=len(m['jobs']),preparation_failures=sum(s['preparation_status']!='VALID' for s in m['scenarios']),stratified_statistics=strata,paired_comparisons=comparisons,
                interpretation='Descriptive fixed-snapshot replay only; no pooled absolute JT across fleet sizes; failures included; no superiority claims from smoke/pilot. Contention target and free-flow proxy are not measured rho.')
    atomic_json(outdir/'analysis/summary.json',result)
    return result

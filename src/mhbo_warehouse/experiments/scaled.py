"""Schema-v2 generators; v1 template experiments retain their original path."""
from pathlib import Path
import math
import subprocess
import sys
from time import perf_counter
from .core import atomic_json, read_json, digest, file_hash, source_digest, ALGORITHMS
from mhbo_warehouse.scenarios import FAMILIES, GENERATOR_VERSION
from mhbo_warehouse.scenarios.topologies import DESIGNS

DIAGNOSTIC_FIELDS=('scenario_design','critical_zone_users_fraction','critical_zone_distinct_users','zone_user_counts','contention_target','observed_contention','target_mismatch','vertices','edges','critical_zones','holding_vertices','active_missions','alternatives_min','alternatives_median','alternatives_max','fraction_at_least_two','shared_route_fraction','potential_peak')
COST_FIELDS=('generation_seconds','structural_validation_seconds','catalog_build_seconds','preparation_seconds','preparation_peak_rss_kib','catalog_build_checks')


def validate_scaled(config):
    from .core import validate_config
    if config.get('phase') not in ('smoke','pilot','main','stress'):
        raise ValueError('Unknown scaled phase')
    # Reuse all established optimizer budget conventions without altering v1.
    legacy=dict(config,schema_version=1,templates=[dict(name='validation',file='unused',counts={'fixed':1})],levels=['fixed'])
    if legacy['phase']=='stress': legacy['phase']='main'
    validate_config(legacy)
    # In schema 2, repair configuration must match the shared search contract.
    rmax=config.get('r_max')
    if type(rmax) is not int or rmax<0:
        raise ValueError('r_max must be a nonnegative integer')
    for key in ('mhbo_config','abc_config'):
        if type(config[key].get('r_max')) is not int or config[key]['r_max']!=rmax:
            raise ValueError(f'{key}.r_max differs from shared r_max')
    # Configurable local decode caps, still subordinate to global SearchBudget.
    d=config.get('decoder_limits', {})
    allowed={'checks','labels','alternatives','timing_labels','timing_alternatives','validator_checks'}
    if type(d) is not dict or not set(d).issubset(allowed):
        raise ValueError('Invalid decoder_limits mapping')
    if any(type(v) is not int or v < 1 for v in d.values()):
        raise ValueError('Decoder limits must be positive integers')
    if d.get('checks', 0) > config['max_checks']:
        raise ValueError('decoder_limits.checks may not exceed global max_checks')
    if d.get('labels', 0) > config['max_labels']:
        raise ValueError('decoder_limits.labels may not exceed global max_labels')
    if d.get('alternatives', 0) > config['max_alternatives']:
        raise ValueError('decoder_limits.alternatives may not exceed max_alternatives')
    gs=config.get('generators')
    if not isinstance(gs,list) or not gs: raise ValueError('generators must be nonempty')
    if len({g['family'] for g in gs})!=len(gs): raise ValueError('Duplicate topology family')
    for g in gs:
        if set(g) not in ({'family','robot_counts'},{'family','robot_counts','design'}) or g.get('family') not in FAMILIES or g.get('design','legacy') not in DESIGNS: raise ValueError('Invalid generator')
        counts=g['robot_counts']
        if not isinstance(counts,list) or not counts or any(type(n) is not int or not 2<=n<=24 for n in counts) or len(set(counts))!=len(counts): raise ValueError('Invalid/duplicate robot counts')
    targets=config.get('contention_targets')
    if not isinstance(targets,list) or not targets or any(x not in ('low','medium','high') for x in targets) or len(set(targets))!=len(targets): raise ValueError('Invalid contention targets')
    p=config.get('preparation')
    if not isinstance(p,dict) or set(p)!= {'max_checks','max_reservations','route_searches','route_expansions','combinations','timeout_seconds'}: raise ValueError('Explicit preparation limits required')
    for key in set(p)-{'timeout_seconds'}:
        if type(p[key]) is not int or p[key]<0: raise ValueError('Invalid preparation limit '+key)
    for val in (p['timeout_seconds'],config['timeout_seconds']):
        if type(val) not in (int,float) or not math.isfinite(val) or val<=0: raise ValueError('Timeout must be finite and positive')


def matrix(config):
    """No generation or search; stable planned matrix, including failed preparations."""
    for g in config['generators']:
        for n in g['robot_counts']:
            for target in config['contention_targets']:
                for rep in range(config['replicates']):
                    key=(g['family'],n,target,rep)
                    # Distinct base namespaces give disjoint phase seed families.
                    seed=(config['scenario_seed_base']<<128)+int(digest(key)[:32],16)
                    algseed=(config['optimizer_seed_base']<<128)+int(digest(('algorithm',*key))[:32],16)
                    yield dict(scenario_id=f'{g["family"]}-n{n}-{target}-r{rep:03}',topology=g['family'],level=target,contention_target=target,robot_count=n,repetition=rep,scenario_seed=seed,optimizer_seed=algseed)


def prepare_scaled(project, config, outdir):
    project=Path(project).resolve(); outdir=Path(outdir).resolve()
    if outdir.exists() and any(outdir.iterdir()): raise ValueError('Experiment directory nonempty; resume using run')
    inputs=outdir/'inputs'; (inputs/'configs').mkdir(parents=True)
    hashes={}; scenarios=[]; profiles={}
    def register(path):
        rel=str(path.relative_to(outdir)); hashes[rel]=file_hash(path); return rel
    for alg,key in [('M0','mhbo_config'),('D-ABC','abc_config')]:
        path=inputs/'configs'/f'{alg}.json'; atomic_json(path,config[key]); register(path)
    for meta in matrix(config):
        directory=inputs/'prepared'/meta['scenario_id']; directory.mkdir(parents=True)
        design=next(g.get('design','legacy') for g in config['generators'] if g['family']==meta['topology'])
        meta['scenario_design']=design
        request=dict(generator=dict(family=meta['topology'],robot_count=meta['robot_count'],contention_target=meta['contention_target'],seed=meta['scenario_seed'],design=design),limits=config['preparation'],k_max=config['k_max'])
        rq=directory/'request.json'; atomic_json(rq,request); register(rq)
        start=perf_counter(); error=None
        try:
            proc=subprocess.run([sys.executable,'-m','mhbo_warehouse.experiments.prepare_worker',str(rq),str(directory)],capture_output=True,text=True,timeout=config['preparation']['timeout_seconds'])
            if proc.returncode: error='WORKER_FAILED: '+proc.stderr[-2000:]
        except subprocess.TimeoutExpired:
            error='TIMEOUT: hard per-scenario preparation deadline'
        except OSError as exc:
            error='WORKER_FAILED: '+str(exc)
        report=read_json(directory/'preparation.json') if (directory/'preparation.json').exists() else {}
        if error: report.update(status='TIMEOUT' if error.startswith('TIMEOUT') else 'WORKER_FAILED',error=error)
        if report.get('status') not in ('VALID','SEARCH_LIMIT','INVALID_INPUT','TIMEOUT','WORKER_FAILED'): report.update(status='WORKER_FAILED',error='Missing completed worker report')
        report['parent_elapsed_seconds']=perf_counter()-start
        atomic_json(directory/'preparation.json',report)
        meta['preparation_report']=register(directory/'preparation.json')
        meta.update(preparation_status=report['status'],preparation_error=report.get('error') or report.get('issues'),scenario=None,catalog=None,catalog_id=None,snapshot_fingerprint=report.get('snapshot_fingerprint'))
        if (directory/'scenario.json').exists(): meta['scenario']=register(directory/'scenario.json')
        if report['status']=='VALID':
            meta['catalog']=register(directory/'catalog.json'); meta['catalog_id']=report['catalog_id']; meta.update(report['diagnostics'])
        meta.update(report.get('timings',{}))
        meta['preparation_seconds']=report['parent_elapsed_seconds']; meta['preparation_peak_rss_kib']=report.get('peak_rss_kib')
        meta['catalog_build_checks']=report.get('catalog_build_checks',0)
        scenarios.append(meta); profiles[meta['scenario_id']]=report
    jobs=[dict(id=f'{s["scenario_id"]}--{a.replace("-", "")}',scenario_id=s['scenario_id'],algorithm=a,seed=s['optimizer_seed']) for s in scenarios for a in ALGORITHMS]
    manifest=dict(schema_version=2,generator_version=GENERATOR_VERSION,phase=config['phase'],source_digest=source_digest(project),config=config,inputs_sha256=hashes,scenarios=scenarios,jobs=jobs,description='Fixed snapshot paired plan replay; target contention is not measured utilization; failed preparations remain planned jobs')
    manifest['manifest_id']=digest(manifest)
    atomic_json(outdir/'manifest.json',manifest); atomic_json(outdir/'preparation_profile.json',profiles)
    return manifest


def preparation_failure_record(outdir,m,job,sc,temp,target):
    """Record a non-launch as a failure, without creating a fictitious solver plan."""
    from .core import _record
    import os
    record=_record(job,sc,m['config'],temp,perf_counter(),None,error='Preparation '+sc['preparation_status']+': '+str(sc.get('preparation_error')))
    record.update(status='PREPARATION_'+sc['preparation_status'],reported_status=None,termination_reason='PREPARATION_FAILED',expected_catalog_id=None,scenario_sha256=m['inputs_sha256'].get(sc.get('scenario')),catalog_sha256=None,source_digest=m['source_digest'],manifest_id=m['manifest_id'],artifact_sha256={})
    for k in DIAGNOSTIC_FIELDS+COST_FIELDS: record[k]=sc.get(k)
    record['preparation_status']=sc['preparation_status']
    record['record_digest']=digest(record)
    atomic_json(temp/'record.json',record)
    if target.exists(): raise ValueError('Incomplete target directory')
    os.replace(temp,target)
    return True,record

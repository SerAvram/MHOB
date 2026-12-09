"""Frozen paired experiments, atomic per-run artifacts and resumable execution.

This is *fixed-snapshot plan replay*, not a physical AMR or online event simulator.
All algorithmic work runs in an isolated CLI subprocess with strict resource caps.
"""

from __future__ import annotations

import csv
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile
from time import perf_counter

from mhbo_warehouse.io.schemas import load_snapshot, encode
from mhbo_warehouse.io.planning import dump_catalogs
from mhbo_warehouse.planning.budgets import SearchBudget
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.planning.results import Status

ALGORITHMS = ('B', 'M0', 'D-ABC')
SCHEMA = 1


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def file_hash(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile('w', dir=path.parent, prefix=path.name + '.', suffix='.tmp', delete=False, encoding='utf-8') as f:
        temp = Path(f.name)
        json.dump(value, f, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        f.write('\n')
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def source_digest(project):
    """Prevent comparing binaries after editing the algorithms between runs."""
    root = Path(project) / 'src' / 'mhbo_warehouse'
    source_paths = sorted(root.rglob('*.py'))
    h = hashlib.sha256()
    for file in source_paths:
        h.update(str(file.relative_to(root)).encode('utf-8'))
        h.update(file_hash(file).encode('ascii'))
    return h.hexdigest()


def _relative(project, path):
    return str(Path(path).relative_to(project))


def validate_config(config):
    if config.get('schema_version') == 2:
        from .scaled import validate_scaled
        return validate_scaled(config)
    if config.get('schema_version') != SCHEMA:
        raise ValueError('Unsupported experiment schema')
    if config.get('phase') not in ('smoke', 'pilot', 'main'):
        raise ValueError('Unknown phase')
    if config['phase'] == 'main' and not config.get('freeze'):
        raise ValueError('Main series requires a pilot freeze record; run freeze first')
    if not isinstance(config.get('templates'), list) or not config['templates']:
        raise ValueError('At least one template is required')
    if not config.get('levels') or not isinstance(config['levels'], list):
        raise ValueError('At least one level is required')
    for key in ('replicates', 'k_max', 'max_evals', 'max_checks', 'max_reservations', 'max_labels', 'max_live_labels', 'max_alternatives', 'validator_checks', 'validator_reservations', 'optimizer_seed_base', 'scenario_seed_base'):
        if type(config.get(key)) is not int or config[key] < 1:
            raise ValueError(f'{key} must be a positive integer')
    if not isinstance(config.get('timeout_seconds'), (float, int)) or config['timeout_seconds'] <= 0:
        raise ValueError('timeout_seconds must be positive')
    p, n = config['mhbo_config']['p_max'], config['abc_config']['n_sources']
    if config['max_evals'] < 4 * max(p, n):
        raise ValueError('Need Emax >= 4*max(Pmax,Nsources)')
    if any(config[x]['e_init'] > config['max_evals']//2 for x in ('mhbo_config', 'abc_config')):
        raise ValueError('Initialization must not exceed Emax/2')
    for t in config['templates']:
        if not {'name', 'file', 'counts'} <= set(t):
            raise ValueError('Malformed scenario template')
        if any(level not in t['counts'] or type(t['counts'][level]) is not int or t['counts'][level] < 1 for level in config['levels']):
            raise ValueError(f'Invalid counts for template {t["name"]}')


def make_scenario(source, count, seed, label):
    """Derived fixed snapshots: controlled number of concurrent assigned missions.

    Task service times are varied by 0 or 1 quantum (within the source model),
    independently of congestion level. No unmodelled events or new geometry.
    """
    clone = json.loads(json.dumps(source))
    s = clone['snapshot']
    rng = random.Random(seed)
    candidates = sorted(r['id'] for r in s['robots'] if r.get('task_id') is not None)
    if count > len(candidates):
        raise ValueError('More requested active robots than the source template')
    chosen = set(rng.sample(candidates, count))
    selected_tasks = {r['task_id'] for r in s['robots'] if r['id'] in chosen}
    s['robots'] = [r for r in s['robots'] if r['id'] in chosen]
    s['tasks'] = [t for t in s['tasks'] if t['id'] in selected_tasks]
    s['assignments'] = [a for a in s['assignments'] if a['robot_id'] in chosen and a['task_id'] in selected_tasks]
    s['locked_prefixes'] = [p for p in s.get('locked_prefixes', []) if p['robot_id'] in chosen]
    # Variations in station service time, not in robot kinematics or safety geometry.
    quantum = Decimal(s['timebase']['quantum_s'])
    for task in s['tasks']:
        for field in ('pickup_seconds', 'delivery_seconds'):
            old = Decimal(task[field])
            task[field] = str(old + quantum * rng.randint(0, 1))
    s['id'] = f'exp-{label}-{digest((count,seed,sorted(chosen)))[:12]}'
    s['catalog_version'] = f'exp-{digest((s["id"],label))[:12]}'
    return clone


def prepare(project, config_path, outdir):
    project, outdir = Path(project).resolve(), Path(outdir).resolve()
    config = read_json(config_path)
    validate_config(config)
    if config['schema_version'] == 2:
        from .scaled import prepare_scaled
        return prepare_scaled(project, config, outdir)
    if outdir.exists() and any(outdir.iterdir()):
        raise ValueError('Experiment directory already exists and is non-empty; use run to resume')
    inputs = outdir / 'inputs'
    (inputs / 'scenarios').mkdir(parents=True, exist_ok=True)
    (inputs / 'catalogs').mkdir(parents=True, exist_ok=True)
    (inputs / 'configs').mkdir(parents=True, exist_ok=True)
    hashes = {}
    def register(path):
        rel = str(path.relative_to(outdir))
        hashes[rel] = file_hash(path)
        return rel
    for alg, key in [('M0', 'mhbo_config'), ('D-ABC', 'abc_config')]:
        atomic_json(inputs/'configs'/f'{alg}.json', config[key])
        register(inputs/'configs'/f'{alg}.json')
    prepared = []
    preparation_timings = {}
    for t in config['templates']:
        origin = project / t['file']
        if not origin.is_file() or not origin.resolve().is_relative_to(project):
            raise ValueError(f'Template unavailable: {t["file"]}')
        template = read_json(origin)
        if set(template) != {'schema_version', 'snapshot'}:
            raise ValueError('Malformed source snapshot')
        for level in config['levels']:
            for rep in range(config['replicates']):
                label = f'{t["name"]}-{level}-r{rep:03d}'
                seed = config['scenario_seed_base'] + int(digest((t['name'], level, rep))[:8], 16)
                optimizer_seed = config['optimizer_seed_base'] + int(digest(('alg',t['name'],level,rep))[:8], 16)
                body = make_scenario(template, t['counts'][level], seed, label)
                sf = inputs / 'scenarios' / f'{label}.json'
                atomic_json(sf, body)
                snap = load_snapshot(sf)
                budget = SearchBudget(max_checks=config['max_checks'], max_reservations=config['max_reservations'])
                generated = generate_catalogs(snap, budget, config['k_max'])
                if generated.status != Status.VALID or generated.catalogs is None:
                    raise ValueError(f'Catalog unavailable for {label}: {generated.status}; {generated.issues}')
                cf = inputs / 'catalogs' / f'{label}.json'
                dump_catalogs(generated.catalogs, cf)
                preparation_timings[label] = {'catalog_build_seconds':budget.report()['elapsed_seconds'],'catalog_build_checks':budget.checks}
                prepared.append(dict(scenario_id=label, topology=t['name'], level=level, robot_count=t['counts'][level], repetition=rep, scenario_seed=seed, optimizer_seed=optimizer_seed,
                                     scenario=register(sf), catalog=register(cf), catalog_id=generated.catalogs.catalog_id, snapshot_fingerprint=generated.catalogs.snapshot_fingerprint,
                                     catalog_build_checks=budget.checks))
    jobs = []
    for p in prepared:
        for alg in ALGORITHMS:
            jobs.append(dict(id=f'{p["scenario_id"]}--{alg.replace("-", "")}', scenario_id=p['scenario_id'], algorithm=alg, seed=p['optimizer_seed']))
    manifest = dict(schema_version=SCHEMA, phase=config['phase'], source_digest=source_digest(project), config=config,
                    inputs_sha256=hashes, scenarios=prepared, jobs=jobs, description='Fixed-snapshot paired plan replay, not physical online simulation')
    manifest['manifest_id'] = digest(manifest)
    atomic_json(outdir / 'manifest.json', manifest)
    atomic_json(outdir / 'preparation_profile.json', preparation_timings)
    return manifest


def verified_manifest(project, outdir):
    project, outdir = Path(project).resolve(), Path(outdir).resolve()
    m = read_json(outdir/'manifest.json')
    extracted = dict(m)
    claim = extracted.pop('manifest_id', None)
    if claim != digest(extracted):
        raise ValueError('Manifest integrity failure')
    if m['source_digest'] != source_digest(project):
        raise ValueError('Program source changed since prepare; do not mix experiment binaries')
    for rel, expected in m['inputs_sha256'].items():
        path = (outdir/rel).resolve()
        if not path.is_relative_to(outdir) or not path.is_file() or file_hash(path) != expected:
            raise ValueError(f'Experiment input changed: {rel}')
    return m


def _counters(report):
    return report.get('counters') or {}


def _objective(report):
    item = report.get('model_best')
    if item:
        a = item['j_t']
        value = float(Fraction(a['numerator'], a['denominator'])) if isinstance(a, dict) else float(a)
        return value, float(Decimal(item['j_l']))
    metric = report.get('metrics')
    if metric and 'mean_flow_seconds' in metric:
        a = metric['mean_flow_seconds']
        value = float(Fraction(a['numerator'], a['denominator'])) if isinstance(a, dict) else float(a)
        return value, float(Decimal(metric['remaining_distance_m']))
    return None, None


def _objective_exact(report):
    best = report.get('model_best')
    if best is not None:
        t = best['j_t']
        jt = Fraction(t['numerator'], t['denominator']) if isinstance(t, dict) else Fraction(str(t))
        return str(jt), str(Decimal(best['j_l']))
    metrics = report.get('metrics') or {}
    if 'mean_flow_seconds' in metrics:
        t = metrics['mean_flow_seconds']
        jt = Fraction(t['numerator'],t['denominator']) if isinstance(t,dict) else Fraction(str(t))
        return str(jt), str(Decimal(metrics['remaining_distance_m']))
    return None,None


def replay_events(plan, scenario):
    """Event log of scheduled operations, not observed robot telemetry."""
    quantum = Decimal(scenario['snapshot']['timebase']['quantum_s'])
    events=[]
    for robot in plan['plan']['robots']:
        for op in robot['operations']:
            for action,tick in [('start',op['start']),('end',op['end'])]:
                if tick is None:
                    continue
                events.append(dict(tick=tick, time_seconds=str(Decimal(tick)*quantum),
                                   action=action,robot_id=robot['robot_id'],operation_id=op['id'],kind=op['kind'],
                                   resource_ref=op.get('edge_id') or op.get('vertex') or ''))
    # [a,b) convention: ending events precede starting events at equal tick.
    return sorted(events,key=lambda e:(e['tick'],0 if e['action']=='end' else 1,e['robot_id'],e['operation_id']))


def replay_metrics(plan, scenario):
    """Deterministic scheduled-operation replay (NO execution delays injected)."""
    sp = scenario['snapshot']
    quantum = Decimal(sp['timebase']['quantum_s'])
    starts = {t['id']:t['release_tick'] for t in sp['tasks']}
    edges = {e['id']:Decimal(e['length']) for e in sp['graph']['edges']}
    finished = {}
    wait_ticks = 0
    distance = Decimal(0)
    makespan = 0
    count_ops = 0
    for robot in plan['plan']['robots']:
        for op in robot['operations']:
            count_ops += 1
            if op['kind'] == 'wait':
                wait_ticks += op['end'] - op['start']
            if op['kind'] == 'move':
                distance += edges[op['edge_id']]
            if op['kind'] == 'delivery':
                finished[op['task_id']] = op['end']
            if op['end'] is not None:
                makespan = max(makespan, op['end'])
    if len(finished) != len(starts):
        raise ValueError('Incomplete delivery replay')
    flow = sum((Decimal(finished[k]-v) for k,v in starts.items()), Decimal(0))
    return dict(replay_jt=float(flow*quantum/len(starts)) if starts else None,
                replay_jl=float(distance), wait_seconds=float(wait_ticks*quantum),
                makespan_seconds=float(Decimal(makespan-sp['now'])*quantum),
                deliveries=len(finished), planned_operations=count_ops)


def _record(job, scenario_meta, config, stage, started, proc, error=None):
    report_file = stage / 'report.json'
    try:
        report = read_json(report_file) if report_file.exists() else {}
    except (OSError, json.JSONDecodeError, UnicodeError) as exc:
        report = {}
        error = f'Unreadable solver report: {exc}'
    valid = False
    validator = None
    metrics = {}
    if proc and proc.returncode == 0 and report.get('status') == 'VALID' and report.get('output_written') and (stage/'plan.json').is_file():
        cmd = [sys.executable, '-m', 'mhbo_warehouse', str(stage/'scenario.json'), str(stage/'plan.json'),
               '--max-checks',str(config['validator_checks']), '--max-reservations',str(config['validator_reservations'])]
        # Scenario reference is a copy of the frozen source.
        try:
            vr = subprocess.run(cmd, capture_output=True, text=True, timeout=config['timeout_seconds'])
            (stage/'validator.stdout.txt').write_text(vr.stdout, encoding='utf-8')
            (stage/'validator.stderr.txt').write_text(vr.stderr, encoding='utf-8')
            validator = json.loads(vr.stdout)
            valid = vr.returncode == 0 and validator.get('status') == 'VALID'
        except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError) as exc:
            error = f'Independent validation exception: {exc}'
        if valid:
            try:
                plan_json=read_json(stage/'plan.json')
                scenario_json=read_json(stage/'scenario.json')
                metrics = replay_metrics(plan_json,scenario_json)
                events=replay_events(plan_json,scenario_json)
                with (stage/'scheduled_events.csv').open('w',newline='',encoding='utf-8') as f:
                    writer=csv.DictWriter(f,fieldnames=['tick','time_seconds','action','robot_id','operation_id','kind','resource_ref'])
                    writer.writeheader()
                    writer.writerows(events)
                jt, jl = _objective(report)
                if jt is None or jl is None or abs(jt-metrics['replay_jt']) > 1e-8 or abs(jl-metrics['replay_jl']) > 1e-8:
                    valid = False
                    error = f'Replay/objective mismatch: solver={(jt,jl)}, replay={metrics}'
            except (ValueError, KeyError, TypeError) as exc:
                valid = False
                error = f'Replay failure: {exc}'
    counts = _counters(report)
    if valid:
        status='VALID'
    elif error and 'timeout' in error.lower():
        status='TIMEOUT'
    elif error and 'Replay' in error:
        status='REPLAY_MISMATCH'
    elif validator and validator.get('status') != 'VALID':
        status='VALIDATION_FAILED'
    else:
        status='INVALID_OR_FAILED'
    if not valid and error is None:
        error = f'Solver status {report.get("status", "NO_REPORT")}; rc={None if proc is None else proc.returncode}; validator={None if validator is None else validator.get("status")}'
    exact_t, exact_l=_objective_exact(report) if valid else (None,None)
    return dict(schema_version=1, id=job['id'], scenario_id=job['scenario_id'], topology=scenario_meta['topology'], level=scenario_meta['level'], robot_count=scenario_meta['robot_count'], repetition=scenario_meta['repetition'], seed=job['seed'], algorithm=job['algorithm'],
                status=status, feasible=valid, reported_status=report.get('status'), termination_reason=report.get('termination_reason'), error=error,
                run_id=report.get('run_id'), catalog_id=report.get('catalog_id'), solver_exit=None if proc is None else proc.returncode,
                wall_seconds=perf_counter()-started, optimizer_seconds=counts.get('elapsed_seconds'), evals=(counts.get('counts') or {}).get('evals', 0),
                decodes=(counts.get('counts') or {}).get('decodes', 0), resource_checks=counts.get('checks', 0), reservations=counts.get('reservations',0),
                labels=(counts.get('counts') or {}).get('labels',0), peak_live_labels=counts.get('peak_live_labels',0),
                duplicate_genotypes=report.get('duplicate_genotypes',None),
                jt=_objective(report)[0] if valid else None, jl=_objective(report)[1] if valid else None,
                jt_exact=exact_t, jl_exact=exact_l, **(metrics if valid else {}))


def run_one(project, outdir, m, job):
    by_id = {x['scenario_id']:x for x in m['scenarios']}
    sc = by_id[job['scenario_id']]
    target = outdir/'runs'/job['id']
    final = target/'record.json'
    if final.is_file():
        rec = read_json(final)
        if rec.get('id') != job['id'] or rec.get('algorithm') != job['algorithm'] or rec.get('scenario_id') != job['scenario_id']:
            raise ValueError(f'Corrupt completed run record: {final}')
        if m['schema_version']==2 and (rec.get('manifest_id')!=m['manifest_id'] or rec.get('source_digest')!=m['source_digest'] or 'record_digest' not in rec):
            raise ValueError('Stale/incomplete scaled record')
        check_artifacts(target,rec)
        return False, rec
    temp = outdir/'runs'/f'.{job["id"]}.inprogress'
    if temp.exists():
        shutil.rmtree(temp)
    temp.mkdir(parents=True)
    if sc.get('preparation_status', 'VALID') != 'VALID':
        from .scaled import preparation_failure_record
        return preparation_failure_record(outdir,m,job,sc,temp,target)
    scenario = outdir/sc['scenario']
    catalog = outdir/sc['catalog']
    shutil.copyfile(scenario, temp/'scenario.json')
    # Hash check before launching, ensuring one unchanged catalogue across all methods.
    if file_hash(scenario) != file_hash(temp/'scenario.json'):
        raise ValueError('Scenario copy mismatch')
    config = m['config']
    cmd = [sys.executable,'-m','mhbo_warehouse','plan',str(temp/'scenario.json'), '--algorithm',job['algorithm'],
           '--catalogs-input',str(catalog),'--output',str(temp/'plan.json'),'--report',str(temp/'report.json'),
           '--k-max',str(config['k_max']), '--max-evals',str(config['max_evals']), '--max-checks',str(config['max_checks']),
           '--max-reservations',str(config['max_reservations']), '--max-labels',str(config['max_labels']),
           '--max-live-labels',str(config['max_live_labels']), '--max-alternatives',str(config['max_alternatives']), '--r-max',str(config['r_max'])]
    # v0.6.2: optional, explicitly frozen per-decoder local limits.
    if m['schema_version'] == 2:
        for key, val in config.get('decoder_limits', {}).items():
            cmd.extend(['--decoder-' + key.replace('_', '-'), str(val)])
    if config.get('deadline_seconds') is not None:
        cmd.extend(['--deadline-seconds',str(config['deadline_seconds'])])
    if job['algorithm'] in ('M0','D-ABC'):
        cmd.extend(['--seed',str(job['seed']), '--config',str(outdir/f'inputs/configs/{job["algorithm"]}.json')])
    start = perf_counter()
    proc = None
    error = None
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=config['timeout_seconds'])
        (temp/'solver.stdout.txt').write_text(proc.stdout, encoding='utf-8')
        (temp/'solver.stderr.txt').write_text(proc.stderr, encoding='utf-8')
    except subprocess.TimeoutExpired as exc:
        error = f'Subprocess timeout after {config["timeout_seconds"]}s'
        (temp/'solver.stdout.txt').write_bytes(exc.stdout or b'')
        (temp/'solver.stderr.txt').write_bytes(exc.stderr or b'')
    except OSError as exc:
        error = f'Subprocess error: {exc}'
    record = _record(job, sc, config, temp, start, proc, error=error)
    if m['schema_version'] == 2:
        from .scaled import DIAGNOSTIC_FIELDS, COST_FIELDS
        for key in DIAGNOSTIC_FIELDS+COST_FIELDS:
            record[key] = sc.get(key)
        record['preparation_status'] = sc['preparation_status']
    record['expected_catalog_id'] = sc['catalog_id']
    if record['feasible'] and record['catalog_id'] != sc['catalog_id']:
        record.update(status='CATALOG_MISMATCH', feasible=False, jt=None, jl=None, error='Catalog ID unexpectedly differs')
    record['scenario_sha256'] = m['inputs_sha256'][sc['scenario']]
    record['catalog_sha256'] = m['inputs_sha256'][sc['catalog']]
    record['source_digest'] = m['source_digest']
    record['manifest_id'] = m['manifest_id']
    record['artifact_sha256']={f.name:file_hash(f) for f in temp.iterdir() if f.is_file() and f.name!='record.json'}
    if m['schema_version'] == 2:
        record['record_digest'] = digest(record)
    atomic_json(temp/'record.json', record)
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():
        raise ValueError('Incomplete target directory present; resolve before rerun')
    os.replace(temp,target)
    return True, record


def run(project, outdir, max_runs=None):
    project, outdir = Path(project).resolve(), Path(outdir).resolve()
    manifest = verified_manifest(project, outdir)
    if max_runs is not None and max_runs < 1:
        raise ValueError('--max-runs must be positive')
    new = 0
    for index, job in enumerate(manifest['jobs'],1):
        if max_runs is not None and new >= max_runs:
            break
        executed, rec = run_one(project, outdir, manifest, job)
        if executed:
            new += 1
            print(f'[{index}/{len(manifest["jobs"])}] {job["id"]}: {rec["status"]}, JT={rec.get("jt")}, evals={rec["evals"]}', flush=True)
    remaining = sum(not (outdir/'runs'/j['id']/'record.json').is_file() for j in manifest['jobs'])
    print(f'New: {new}; pending: {remaining}; total: {len(manifest["jobs"])}', flush=True)
    return new, remaining


def check_artifacts(target, record):
    if 'record_digest' in record:
        payload = dict(record)
        expected = payload.pop('record_digest')
        if digest(payload) != expected:
            raise ValueError('Run record integrity failure')
    for name, fingerprint in record.get('artifact_sha256',{}).items():
        path=(target/name).resolve()
        if not path.is_relative_to(target.resolve()) or not path.is_file() or file_hash(path)!=fingerprint:
            raise ValueError(f'Run artifact changed: {path}')


def load_records(project, outdir):
    m = verified_manifest(project,outdir)
    outdir = Path(outdir).resolve()
    records=[]
    for job in m['jobs']:
        file=outdir/'runs'/job['id']/'record.json'
        if file.is_file():
            r=read_json(file)
            if (r['manifest_id']!=m['manifest_id'] or r['source_digest'] != m['source_digest'] or r['id']!=job['id']
                or r['catalog_sha256']!=m['inputs_sha256'].get(next(s for s in m['scenarios'] if s['scenario_id']==job['scenario_id'])['catalog'])):
                raise ValueError(f'Corrupt run metadata: {file}')
            if m['schema_version']==2 and 'record_digest' not in r:
                raise ValueError('Missing scaled record digest')
            check_artifacts(file.parent,r)
            records.append(r)
    return m, records

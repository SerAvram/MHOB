"""Offline budget calibration for unchanged v0.6.1 algorithms.

All recommendations are *provisional*, based on B reference runs. They do
not guarantee metahueristic operator coverage and never select by JT/JL.
"""
from __future__ import annotations
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path


def _load(project: Path, out: Path):
    from mhbo_warehouse.experiments.core import load_records
    return load_records(project, out)


def _roundup(value: float, block: int) -> int:
    return int(math.ceil(value / block) * block)


def _report(out: Path, manifest: dict, records: list[dict]) -> dict:
    by_id = {r['id']: r for r in records}
    rows = []
    missing = []
    for job in manifest['jobs']:
        rec = by_id.get(job['id'])
        if not rec:
            missing.append(job['id'])
            continue
        report_path = out / 'runs' / job['id'] / 'report.json'
        raw = json.loads(report_path.read_text(encoding='utf-8')) if report_path.is_file() else {}
        evaluations = raw.get('evaluations') or []
        init = [e for e in evaluations if str(e.get('phase', '')).split(':')[0] == 'initialization']
        post = [e for e in evaluations if str(e.get('phase', '')).split(':')[0] not in ('initialization', 'feasibility-only')]
        if job['algorithm'] == 'M0':
            initial = raw.get('initial_population_size')
            coverage = {'flights_started': len(raw.get('flights') or []), 'flights_completed': sum(bool(f.get('completed')) for f in raw.get('flights') or [])}
            required = manifest['config']['mhbo_config']['p_max']
            operations_done = bool(coverage['flights_completed'])
        elif job['algorithm'] == 'D-ABC':
            initial = raw.get('initial_sources')
            coverage = {'cycles_started': (raw.get('search_counts') or {}).get('cycles_started'), 'cycles_completed': (raw.get('search_counts') or {}).get('cycles_completed')}
            required = manifest['config']['abc_config']['n_sources']
            operations_done = bool(coverage['cycles_completed'])
        else:
            initial = None
            required = None
            coverage = {}
            operations_done = None
        # The solver reports attempts, including interrupted EVALs. Use the
        # per-attempt records, not the raw EVAL count, for coverage decisions.
        valid_init = sum(e.get('status') == 'VALID' for e in init)
        valid_post = sum(e.get('status') == 'VALID' for e in post)
        if job['algorithm'] == 'B':
            depth = 'BASELINE_VALID' if rec.get('feasible') else 'BASELINE_FAILED'
        elif not rec.get('feasible'):
            depth = 'NO_VALID_PLAN'
        elif initial is None:
            depth = 'INSUFFICIENT_DATA'
        elif initial < required:
            depth = 'INITIALIZATION_INCOMPLETE'
        elif not operations_done or valid_post == 0:
            depth = 'SEARCH_NOT_DEMONSTRATED'
        else:
            depth = 'OPERATOR_COVERAGE_OBSERVED'
        counters = raw.get('counters') or {}
        counts = counters.get('counts') or {}
        rows.append({
            'id': job['id'], 'scenario_id': job['scenario_id'], 'algorithm': job['algorithm'],
            'status': rec.get('status'), 'termination_reason': rec.get('termination_reason'),
            'eval_attempts': rec.get('evals'), 'eval_valid': sum(e.get('status') == 'VALID' for e in evaluations) if evaluations else (1 if rec.get('feasible') and job['algorithm']=='B' else None),
            'eval_limited': sum(e.get('status') in ('LIMIT','SEARCH_LIMIT') for e in evaluations),
            'initial_population': initial, 'initial_required': required,
            'initial_valid_evals': valid_init if evaluations else None,
            'post_initial_valid_evals': valid_post if evaluations else None,
            'operators': coverage, 'depth': depth,
            'resource_checks': rec.get('resource_checks'), 'reservations': rec.get('reservations'),
            'alternatives': counts.get('alternatives',0), 'labels': counts.get('labels',0),
            'optimizer_seconds': rec.get('optimizer_seconds'), 'peak_live_labels': rec.get('peak_live_labels'),
            'decoder_max_checks': manifest['config'].get('decoder_limits',{}).get('checks',5_000_000),
            'max_checks': manifest['config']['max_checks'],
            'max_alternatives': manifest['config'].get('max_alternatives', 1_000_000),
            'max_live_labels': manifest['config'].get('max_live_labels', 100_000),
            'max_reservations': manifest['config']['max_reservations'],
            'max_evals': manifest['config']['max_evals'],
            'deadline_seconds': manifest['config'].get('deadline_seconds'),
            'robot_count': rec.get('robot_count'), 'topology': rec.get('topology'),
            'mission_load_regime': rec.get('contention_target'),
            'potential_contention_observed': rec.get('observed_contention'),
            'potential_peak': rec.get('potential_peak'),
            'model_valid_not_search_complete': rec.get('status') == 'VALID' and depth not in ('BASELINE_VALID','OPERATOR_COVERAGE_OBSERVED'),
            'repair_attempts': counts.get('repairs', 0),
        })
    return {'manifest_id': manifest['manifest_id'], 'source_digest': manifest['source_digest'],
            'note': 'CALIBRATION ONLY: VALID is plan admissibility, not evidence of completed search or algorithm superiority.',
            'completed': len(rows), 'planned': len(manifest['jobs']), 'pending': missing, 'rows': rows}


def _proposal(report: dict, manifest: dict, *, multiplier: float = 1.5) -> dict:
    """Compute a conservative planning *estimate* per (topology,N,load).

    A successful B evaluation is a reference, not an upper bound on M0/DABC.
    Do not use proposed numbers as validated thresholds without a measured
    metaheuristic operator-coverage gate.
    """
    if not math.isfinite(multiplier) or multiplier < 1:
        raise ValueError('multiplier must be finite and >= 1')
    all_strata = {(s['topology'], s['robot_count'], s['contention_target']) for s in manifest['scenarios']}
    groups = defaultdict(list)
    for r in report['rows']:
        if r['algorithm'] == 'B' and r['status'] == 'VALID':
            groups[(r['topology'], r['robot_count'], r['mission_load_regime'])].append(r)
    target = manifest['config']['max_evals']
    proposed = []
    for topology, n, regime in sorted(all_strata):
        samples = groups.get((topology, n, regime), [])
        if not samples:
            proposed.append({'topology': topology, 'robot_count': n, 'mission_load_regime': regime, 'status': 'MISSING_VALID_BASELINE'})
            continue
        checks = max(float(r['resource_checks']) for r in samples)
        reserve = max(float(r['reservations']) for r in samples)
        alternatives = max(float(r.get('alternatives', 0)) for r in samples)
        seconds = max(float(r['optimizer_seconds']) for r in samples)
        proposed.append({'topology': topology, 'robot_count': n, 'mission_load_regime': regime,
                         'status': 'PROVISIONAL_NOT_VALIDATED', 'baseline_samples': len(samples),
                         'baseline_max_checks': int(checks), 'baseline_max_reservations': int(reserve),
                         'baseline_max_seconds': seconds,
                         'suggested_max_checks': _roundup(max(checks * target * multiplier, checks + 1), 1_000_000),
                         'suggested_max_reservations': _roundup(max(reserve * target * multiplier, reserve + 1), 1_000_000),
                         'suggested_max_alternatives': _roundup(max(alternatives * target * multiplier, alternatives + 1), 100_000),
                         'suggested_deadline_seconds': _roundup(max(seconds * target * multiplier, 20), 10),
                         'suggested_timeout_seconds': _roundup(max(seconds * target * multiplier + 45, 60), 10),
                         'caveat': 'B reference cost is not a proven bound for any alternative genotype; require M0/DABC confirmation.'})
    return {'manifest_id': manifest['manifest_id'], 'eval_target': target,
            'calibration_multiplier': multiplier, 'recommendations': proposed,
            'policy': 'Use only pre-optimization B resource costs to establish preliminary budgets; assess operator coverage separately. Never optimize budgets for winning outcomes.'}


def _check_config(conf: dict) -> list[str]:
    problems = []
    if conf.get('schema_version') != 2: problems.append('schema_version must be 2')
    if conf.get('phase') not in ('pilot', 'smoke'): problems.append('calibration config must be pilot or smoke')
    if conf.get('r_max') != conf.get('mhbo_config',{}).get('r_max') or conf.get('r_max') != conf.get('abc_config',{}).get('r_max'):
        problems.append('r_max mismatch')
    if (conf.get('deadline_seconds') is None or conf.get('timeout_seconds') is None or
        conf['timeout_seconds'] <= conf['deadline_seconds'] + 10):
        problems.append('timeout_seconds must exceed deadline_seconds by more than 10 s (validator/process margin)')
    return problems


def main(argv=None):
    p = argparse.ArgumentParser(description='Safe calibration reports for frozen v0.6.1 experiments')
    p.add_argument('--project', default='.')
    p.add_argument('--out', required=True, help='Existing prepared experiment folder')
    p.add_argument('--output', required=True, help='Write to a file outside immutable inputs')
    p.add_argument('--multiplier', type=float, default=1.5)
    args = p.parse_args(argv)
    root = Path(args.project).resolve(); out = Path(args.out).resolve()
    manifest, records = _load(root, out)
    report = _report(out, manifest, records)
    proposal = _proposal(report, manifest, multiplier=args.multiplier)
    doc = {'report': report, 'provisional_budget_estimates': proposal,
           'config_warnings': _check_config(manifest['config'])}
    target = Path(args.output).resolve()
    if target.is_relative_to(out / 'inputs') or target == out / 'manifest.json':
        p.error('Do not overwrite frozen experiment inputs')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    from collections import Counter
    print(f'Completed: {report["completed"]}/{report["planned"]}. Depth statuses: {dict(Counter(r["depth"] for r in report["rows"]))}')
    print(f'Written: {target}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

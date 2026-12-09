"""CLI: python -m mhbo_warehouse.experiments {prepare,run,analyze,audit,freeze}."""
import argparse
from pathlib import Path
import json
import sys
from .core import prepare, run, verified_manifest, read_json, atomic_json, digest
from .stats import analyze


def build_parser():
    p=argparse.ArgumentParser(description='Fixed-snapshot paired B / MHBO-W / D-ABC experiments')
    p.add_argument('--project',default='.',help='Root of mhbo-warehouse source project')
    sub=p.add_subparsers(dest='command',required=True)
    c=sub.add_parser('prepare',help='Freeze all scenario JSONs and catalogs before running')
    c.add_argument('--config',required=True)
    c.add_argument('--out',required=True)
    i=sub.add_parser('inspect-scenarios',help='List frozen preparation outcomes; never run optimizers')
    i.add_argument('--out',required=True)
    r=sub.add_parser('run',help='Resume pending jobs only; can stop after N new runs')
    r.add_argument('--out',required=True)
    r.add_argument('--max-runs',type=int)
    a=sub.add_parser('analyze',help='Rebuild CSV and paired statistics including failures')
    a.add_argument('--out',required=True)
    u=sub.add_parser('audit',help='Verify manifest input and completed records integrity')
    u.add_argument('--out',required=True)
    f=sub.add_parser('freeze',help='Approve main configuration after reviewing a completed pilot')
    f.add_argument('--pilot',required=True)
    f.add_argument('--main-config',required=True)
    f.add_argument('--out',required=True)
    f.add_argument('--decision-note',required=True)
    return p


def main(argv=None):
    args=build_parser().parse_args(argv)
    project=Path(args.project).resolve()
    try:
        if args.command=='prepare':
            result=prepare(project,args.config,args.out)
            print(f'Prepared {len(result["scenarios"])} snapshots, {len(result["jobs"])} runs; manifest={result["manifest_id"]}')
        elif args.command=='inspect-scenarios':
            m=verified_manifest(project,args.out)
            print(json.dumps(m['scenarios'],ensure_ascii=False,indent=2))
        elif args.command=='run':
            run(project,args.out,args.max_runs)
        elif args.command=='analyze':
            result=analyze(project,args.out)
            print(json.dumps({k:result[k] for k in ('phase','finished_runs','total_planned_runs','pending_runs')},indent=2))
        elif args.command=='audit':
            from .core import load_records
            m, records=load_records(project,args.out)
            print(f'Inputs verified: {len(m["inputs_sha256"])}; complete records: {len(records)}/{len(m["jobs"])}')
        elif args.command=='freeze':
            pilot=analyze(project,args.pilot)
            if pilot['phase']!='pilot' or pilot['incomplete'] or pilot['finished_runs']==0:
                raise ValueError('Pilot must be complete and must contain runs')
            cfg=read_json(args.main_config)
            if cfg['phase'] not in ('main','stress'):
                raise ValueError('The target config must specify phase=main')
            if cfg.get('freeze'):
                raise ValueError('Main configuration is already frozen')
            if len(args.decision_note.strip())<20:
                raise ValueError('Explain budget/parameter choice in at least 20 characters')
            if pilot.get('preparation_failures',0):
                raise ValueError('Resolve pilot preparation failures before freeze; retain failed manifest')
            cfg['freeze']={'pilot_manifest_id':pilot['manifest_id'],'pilot_completed':pilot['finished_runs'],
                           'pilot_summary_digest':digest(pilot),'decision_note':args.decision_note.strip()}
            from .core import validate_config
            validate_config(cfg)
            atomic_json(args.out,cfg)
            print(f'Frozen main config: {args.out}; pilot={pilot["manifest_id"]}')
    except (OSError,ValueError,KeyError,TypeError) as exc:
        print(f'EXPERIMENT ERROR: {exc}',file=sys.stderr)
        return 2
    return 0

if __name__=='__main__':
    raise SystemExit(main())

"""Generate an explicitly separate *provisional* calibration experiment.

Results from this preflight experiment must not be merged into main.
"""
import argparse
import json
from pathlib import Path
from calibration_support_v062 import _check_config


def main(argv=None):
    p=argparse.ArgumentParser(description='Create isolated v0.6.2 preflight config')
    p.add_argument('--template',required=True)
    p.add_argument('--output',required=True)
    p.add_argument('--robot-count',type=int,required=True)
    p.add_argument('--families',nargs='+',choices=['bottleneck','grid','bypass','multi_zone'],default=['bottleneck','grid','bypass','multi_zone'])
    p.add_argument('--regime',choices=['low','medium','high'],default='high')
    p.add_argument('--max-checks',type=int,required=True)
    p.add_argument('--max-reservations',type=int,required=True)
    p.add_argument('--max-evals',type=int,default=16)
    p.add_argument('--max-alternatives',type=int,help='Global alternatives limit; particularly important after D0 coalescing')
    p.add_argument('--max-labels',type=int)
    p.add_argument('--max-live-labels',type=int)
    p.add_argument('--decoder-checks',type=int,required=True,help='Per-EVAL LOCAL D0 checks budget; default v0.6.1 is only 5 million')
    p.add_argument('--decoder-validator-checks',type=int,default=1_000_000)
    p.add_argument('--deadline',type=int,required=True)
    p.add_argument('--timeout',type=int,required=True)
    a=p.parse_args(argv)
    if not 2<=a.robot_count<=24:p.error('robot-count must be 2..24')
    if a.max_checks<1 or a.max_reservations<1 or a.max_evals<1:p.error('budgets must be positive')
    conf=json.loads(Path(a.template).read_text(encoding='utf-8'))
    conf['phase']='pilot';conf.pop('freeze',None)
    conf['generators']=[{**g,'robot_counts':[a.robot_count]} for g in conf['generators'] if g['family'] in a.families]
    if len(conf['generators'])!=len(set(a.families)):p.error('requested family not in template')
    conf['contention_targets']=[a.regime];conf['replicates']=1
    conf['max_checks']=a.max_checks;conf['max_reservations']=a.max_reservations
    conf['max_evals']=a.max_evals;conf['deadline_seconds']=a.deadline;conf['timeout_seconds']=a.timeout
    for key in ('max_alternatives','max_labels','max_live_labels'):
        value=getattr(a,key)
        if value is not None:
            if value<1:p.error(key+' must be positive')
            conf[key]=value
    conf['decoder_limits']={'checks':a.decoder_checks,'validator_checks':a.decoder_validator_checks}
    errors=_check_config(conf)
    if errors:p.error('; '.join(errors))
    # Validate against the *actual* installed experiments configuration contract.
    from mhbo_warehouse.experiments.core import validate_config
    validate_config(conf)
    target=Path(a.output)
    if target.exists():p.error('Refusing to overwrite an existing configuration')
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(conf,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(f'Created {target}: {len(conf["generators"])} snapshots, {3*len(conf["generators"])} jobs (all provisional); do not merge with main')
    return 0


if __name__=='__main__':raise SystemExit(main())

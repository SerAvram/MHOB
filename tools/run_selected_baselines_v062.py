"""Run only frozen B jobs; useful for cost preflight before M0/D-ABC.

Uses the production run_one, with unchanged manifest/source/input integrity.
"""
import argparse
from pathlib import Path
from mhbo_warehouse.experiments.core import verified_manifest, run_one


def main(argv=None):
    p=argparse.ArgumentParser(description='Run selected B references from frozen manifest')
    p.add_argument('--project',default='.')
    p.add_argument('--out',required=True)
    p.add_argument('--topology',action='append',help='Filter family; repeat to select several')
    p.add_argument('--robot-count',type=int,action='append')
    p.add_argument('--mission-load',action='append',choices=['low','medium','high'])
    p.add_argument('--max-new',type=int,default=1)
    a=p.parse_args(argv)
    if a.max_new < 1: p.error('--max-new must be positive')
    project=Path(a.project).resolve();out=Path(a.out).resolve()
    m=verified_manifest(project,out)
    scenarios={s['scenario_id']:s for s in m['scenarios']}
    selection=[]
    for job in m['jobs']:
        if job['algorithm']!='B':continue
        s=scenarios[job['scenario_id']]
        if a.topology and s['topology'] not in a.topology:continue
        if a.robot_count and s['robot_count'] not in a.robot_count:continue
        if a.mission_load and s['contention_target'] not in a.mission_load:continue
        selection.append(job)
    if not selection:p.error('No B jobs match selection')
    n=0
    for job in selection:
        if n>=a.max_new: break
        executed,rec=run_one(project,out,m,job)
        if executed:n+=1
        print(f'{job["id"]}: {rec["status"]} JT={rec.get("jt")} checks={rec.get("resource_checks")} reservations={rec.get("reservations")} elapsed={rec.get("optimizer_seconds")}',flush=True)
    print(f'New: {n}; B jobs selected: {len(selection)}; no M0/DABC jobs executed')
    return 0

if __name__=='__main__':raise SystemExit(main())

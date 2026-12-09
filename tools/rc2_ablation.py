#!/usr/bin/env python3
"""RC2 post-main MHBO-W ablation; config-only interventions, frozen RC2 input reuse.

All runs are paired to the same RC2-Main snapshot, catalog and optimizer seed.
This tool NEVER edits the parent main or any src/mhbo_warehouse code.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import csv
from fractions import Fraction
from hashlib import sha256
import json
import math
import os
import random
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from tempfile import NamedTemporaryFile
from time import perf_counter

from mhbo_warehouse.experiments.core import (
    _record, atomic_json, check_artifacts, digest, file_hash, read_json,
    source_digest, verified_manifest,
)

SPEC_VERSION = 'RC2-ABLATION-1.0'
FROZEN_SHA = '62e38aa8cd8a96d6f197d2be7ab84debe0852372f589c44df09f908392a3eda8'
SOURCE_DIGEST = '4f70bb2481c9adc40a2e93ba0b59b3c68e1724c0845d2ae4f123a5b973920a17'
MAIN_ID = '9c9fd2e853e451efb26f70c1e283aeb0a3a69b0e8e5343ac45fd32855c5075f8'
# All interventions alter only one explicit MHBOConfig field. Global budgets remain unchanged.
VARIANTS = {
    'no_workers': ('worker_evals', 0, 'Disable first-improvement worker neighborhoods (route+order).'),
    'mutation_p0': ('mutation_probability', 0.0, 'Set ordinary brood mutation probability to zero; forced no-drone fallback and worker moves remain enabled.'),
    'no_repair': ('r_max', 0, 'Disable bounded repair inside MHBO EVAL.'),
    'no_refill': ('e_fill', 0, 'Disable post-flight random-population refill.'),
}
EXPECTED_VARIANTS = tuple(VARIANTS)


def check_parent(project: Path, main: Path):
    m = verified_manifest(project, main)
    if m.get('phase') != 'main' or m.get('schema_version') != 2:
        raise ValueError('Requires RC2 scaled main, schema=2')
    if m['manifest_id'] != MAIN_ID or m['source_digest'] != SOURCE_DIGEST:
        raise ValueError('Unexpected frozen RC2 manifest/source; fail closed')
    f = project / 'experiments/configs/rc2_main_FROZEN.json'
    if not f.is_file() or file_hash(f) != FROZEN_SHA:
        raise ValueError('Missing or changed rc2_main_FROZEN.json')
    if len(m['scenarios']) != 240 or len(m['jobs']) != 720:
        raise ValueError('RC2 main incomplete design')
    if len({s['scenario_id'] for s in m['scenarios']}) != 240:
        raise ValueError('Duplicate scenario id')
    cfg = read_json(f)
    if cfg != m['config']:
        raise ValueError('Frozen configuration disagrees with actual main manifest')
    return m


def atomic_csv(path: Path, rows, headers):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile('w', dir=path.parent, prefix=path.name+'.',
                            suffix='.tmp', delete=False, encoding='utf-8', newline='') as f:
        tmp=Path(f.name)
        writer=csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp,path)


def prepare(project: Path, main: Path, out: Path):
    if out.exists() and any(out.iterdir()):
        raise ValueError('Ablation destination must be new/empty; use run to resume')
    parent=check_parent(project,main)
    config=parent['config']
    if config['mhbo_config']['r_max'] != 1:
        raise ValueError('Unexpected M0 base repair setting')
    out.mkdir(parents=True, exist_ok=True)
    files={}
    for name,(field,value,description) in VARIANTS.items():
        sub=deepcopy(config['mhbo_config'])
        old=sub[field]
        if old == value:
            raise ValueError(f'Ablation {name} does not change {field}')
        sub[field]=value
        p=out/'configs'/f'{name}.json'
        atomic_json(p,sub)
        files[str(p.relative_to(out))]=file_hash(p)
    # Fixed ordering: every original scenario × every variant; pilot is repetition zero.
    scenarios=[]
    for meta in parent['scenarios']:
        sid=meta['scenario_id']
        bfile=main/'runs'/f'{sid}--M0'/'record.json'
        if not bfile.is_file():
            raise ValueError(f'Baseline MHBO-W missing: {sid}')
        baseline=read_json(bfile)
        if baseline.get('record_digest') is None:
            raise ValueError(f'Baseline record missing digest: {sid}')
        check_artifacts(bfile.parent,baseline)
        if baseline.get('manifest_id')!=parent['manifest_id'] or baseline.get('status')!='VALID':
            raise ValueError(f'Baseline record invalid or mismatched: {sid}')
        expected_seed=meta['optimizer_seed']
        if baseline['seed'] != expected_seed or baseline['catalog_sha256'] != parent['inputs_sha256'][meta['catalog']]:
            raise ValueError(f'Baseline not matched to input: {sid}')
        scenarios.append(dict(scenario_id=sid, topology=meta['topology'], robot_count=meta['robot_count'],
                              level=meta['level'], repetition=meta['repetition'], optimizer_seed=expected_seed,
                              scenario_sha256=parent['inputs_sha256'][meta['scenario']],
                              catalog_sha256=parent['inputs_sha256'][meta['catalog']],
                              baseline_record_digest=baseline['record_digest']))
    manifest=dict(spec_version=SPEC_VERSION, main_manifest_id=MAIN_ID, source_digest=SOURCE_DIGEST,
                  frozen_config_sha256=FROZEN_SHA, variants={k:dict(field=v[0],value=v[1],description=v[2]) for k,v in VARIANTS.items()},
                  config_sha256=files, scenarios=scenarios,
                  protocol='4 config-only one-factor interventions, identical frozen RC2 scenarios, catalogs, seeds, budgets; run all 10 reps with no exclusions. Pilot = r000 feasibility only; keep all pilot results in final descriptive ablation. No posthoc selection by quality.')
    manifest['manifest_id']=digest(manifest)
    atomic_json(out/'ablation_manifest.json',manifest)
    return manifest


def verify(project:Path,main:Path,out:Path):
    parent=check_parent(project,main)
    am=read_json(out/'ablation_manifest.json')
    claim=am.pop('manifest_id',None)
    if claim != digest(am):
        raise ValueError('Ablation manifest digest mismatch')
    am['manifest_id']=claim
    if am['spec_version']!=SPEC_VERSION or am['main_manifest_id']!=parent['manifest_id'] or am['source_digest']!=parent['source_digest']:
        raise ValueError('Ablation protocol/source mismatch')
    if set(am['variants'])!=set(EXPECTED_VARIANTS) or len(am['scenarios'])!=240:
        raise ValueError('Ablation design changed')
    for name,(field,value,_) in VARIANTS.items():
        if am['variants'][name]['field']!=field or am['variants'][name]['value']!=value:
            raise ValueError('Ablation assignment changed')
        p=out/'configs'/f'{name}.json'
        if file_hash(p)!=am['config_sha256'][f'configs/{name}.json']:
            raise ValueError('Ablation config hash mismatch')
        expected=deepcopy(parent['config']['mhbo_config']); expected[field]=value
        if read_json(p)!=expected:
            raise ValueError('More than one optimizer parameter differs')
    by_id={s['scenario_id']:s for s in parent['scenarios']}
    for s in am['scenarios']:
        pm=by_id.get(s['scenario_id'])
        if pm is None or s['optimizer_seed']!=pm['optimizer_seed'] or s['scenario_sha256']!=parent['inputs_sha256'][pm['scenario']] or s['catalog_sha256']!=parent['inputs_sha256'][pm['catalog']]:
            raise ValueError('Ablation snapshot/seed mapping changed')
    return parent,am,by_id


def job_id(sid,variant):
    return f'{sid}--{variant}'


def verify_record(path, sid, variant, am, meta):
    rec=read_json(path)
    if rec.get('record_digest') != digest({k:v for k,v in rec.items() if k!='record_digest'}):
        raise ValueError('Ablation record digest mismatch: '+str(path))
    expected={'id':job_id(sid,variant),'scenario_id':sid,'variant':variant,
              'source_digest':am['source_digest'],'ablation_manifest_id':am['manifest_id'],
              'seed':meta['optimizer_seed'],'scenario_sha256':meta['scenario_sha256'],
              'catalog_sha256':meta['catalog_sha256'],'baseline_record_digest':meta['baseline_record_digest']}
    for k,v in expected.items():
        if rec.get(k)!=v: raise ValueError(f'Wrong ablation record {k}: {path}')
    if rec.get('config_sha256')!=am['config_sha256'][f'configs/{variant}.json']:
        raise ValueError('Wrong ablation config digest')
    check_artifacts(path.parent,rec)
    return rec


def run_one(project,main,out,parent,am,by_id,meta,variant):
    sid=meta['scenario_id']; rid=job_id(sid,variant)
    target=out/'runs'/rid
    final=target/'record.json'
    if final.is_file():
        return False,verify_record(final,sid,variant,am,meta)
    if target.exists():
        raise ValueError('Incomplete target must be examined: '+str(target))
    scratch=out/'runs'/f'.{rid}.inprogress'
    if scratch.exists(): shutil.rmtree(scratch)
    scratch.mkdir(parents=True)
    sc=by_id[sid]; cfg=parent['config']
    src=main/sc['scenario']; cat=main/sc['catalog']
    shutil.copyfile(src,scratch/'scenario.json')
    if file_hash(scratch/'scenario.json')!=meta['scenario_sha256'] or file_hash(cat)!=meta['catalog_sha256']:
        raise ValueError('Input changed during run: '+sid)
    cmd=[sys.executable,'-m','mhbo_warehouse','plan',str(scratch/'scenario.json'),
         '--algorithm','M0','--catalogs-input',str(cat),
         '--output',str(scratch/'plan.json'),'--report',str(scratch/'report.json'),
         '--k-max',str(cfg['k_max']),'--max-evals',str(cfg['max_evals']),
         '--max-checks',str(cfg['max_checks']),'--max-reservations',str(cfg['max_reservations']),
         '--max-labels',str(cfg['max_labels']),'--max-live-labels',str(cfg['max_live_labels']),
         '--max-alternatives',str(cfg['max_alternatives']), '--r-max',str(0 if variant=='no_repair' else cfg['r_max'])]
    for key,val in cfg.get('decoder_limits',{}).items():
        cmd.extend(['--decoder-'+key.replace('_','-'),str(val)])
    cmd.extend(['--deadline-seconds',str(cfg['deadline_seconds']),
                '--seed',str(meta['optimizer_seed']), '--config',str(out/'configs'/f'{variant}.json')])
    t0=perf_counter(); error=None; proc=None
    try:
        proc=subprocess.run(cmd,capture_output=True,text=True,timeout=cfg['timeout_seconds'])
        (scratch/'solver.stdout.txt').write_text(proc.stdout,encoding='utf-8')
        (scratch/'solver.stderr.txt').write_text(proc.stderr,encoding='utf-8')
    except subprocess.TimeoutExpired as exc:
        error=f'Subprocess timeout after {cfg["timeout_seconds"]}s'
        (scratch/'solver.stdout.txt').write_bytes(exc.stdout or b'')
        (scratch/'solver.stderr.txt').write_bytes(exc.stderr or b'')
    except OSError as exc:
        error=f'Subprocess error: {exc}'
    job={'id':rid,'scenario_id':sid,'algorithm':'M0','seed':meta['optimizer_seed']}
    rec=_record(job,sc,cfg,scratch,t0,proc,error=error)
    # _record validates an actual solver plan with the independent VALIDATE CLI.
    rec.update(variant=variant,ablation_manifest_id=am['manifest_id'],
               source_digest=am['source_digest'],baseline_record_digest=meta['baseline_record_digest'],
               scenario_sha256=meta['scenario_sha256'],catalog_sha256=meta['catalog_sha256'],
               config_sha256=am['config_sha256'][f'configs/{variant}.json'],
               expected_catalog_id=sc['catalog_id'])
    if rec.get('feasible') and rec.get('catalog_id')!=sc['catalog_id']:
        rec.update(status='CATALOG_MISMATCH',feasible=False,jt=None,jl=None,
                   jt_exact=None,jl_exact=None,error='Wrong catalog ID')
    rec['artifact_sha256']={p.name:file_hash(p) for p in scratch.iterdir() if p.is_file() and p.name!='record.json'}
    rec['record_digest']=digest(rec)
    atomic_json(scratch/'record.json',rec)
    os.replace(scratch,target)
    return True,rec


def run(project,main,out,stage,max_runs):
    parent,am,by_id=verify(project,main,out)
    if max_runs is not None and max_runs<1:raise ValueError('--max-runs must be positive')
    targets=[s for s in am['scenarios'] if (s['repetition']==0 if stage=='pilot' else True)]
    jobs=[(s,v) for s in targets for v in EXPECTED_VARIANTS]
    if stage=='all':
        pre=[(s,v) for s,v in jobs if s['repetition']==0]
        missing_pilot=[(s['scenario_id'],v) for s,v in pre if not (out/'runs'/job_id(s['scenario_id'],v)/'record.json').is_file()]
        if missing_pilot:
            raise ValueError('Complete all 96 pilot ablation jobs before --stage all')
        for s,v in pre:
            rec=verify_record(out/'runs'/job_id(s['scenario_id'],v)/'record.json',s['scenario_id'],v,am,s)
            if rec.get('status') in ('CATALOG_MISMATCH','REPLAY_MISMATCH','VALIDATION_FAILED') or (rec.get('reported_status') == 'INVALID_INPUT'):
                raise ValueError('Pilot infrastructure/validation failure requires review: '+rec['id'])
    new=0
    for index,(s,variant) in enumerate(jobs,1):
        path=out/'runs'/job_id(s['scenario_id'],variant)/'record.json'
        if path.is_file():
            verify_record(path,s['scenario_id'],variant,am,s)
            continue
        if max_runs is not None and new>=max_runs:break
        created,rec=run_one(project,main,out,parent,am,by_id,s,variant)
        if created:
            new+=1
            print(f'[{index}/{len(jobs)}] {rec["id"]}: {rec["status"]}; JT={rec.get("jt_exact")}; EVAL={rec["evals"]}',flush=True)
    done=sum((out/'runs'/job_id(s['scenario_id'],v)/'record.json').is_file() for s,v in jobs)
    print(f'New={new}; complete={done}/{len(jobs)}; pending={len(jobs)-done}',flush=True)


def exact_objective(rec):
    if rec.get('status')!='VALID' or not rec.get('feasible'):
        return None
    if rec.get('jt_exact') is None or rec.get('jl_exact') is None:
        raise ValueError('VALID record missing exact objective')
    return Fraction(rec['jt_exact']),Fraction(rec['jl_exact'])


def sign_test(wins,losses):
    n=wins+losses
    if n==0:return 1.0
    k=min(wins,losses)
    # exact two-sided binomial tail; standard library, no scipy dependency
    return min(1.0,2*sum(math.comb(n,i) for i in range(k+1))/2**n)


def paired_comparison(reference,variant):
    r=exact_objective(reference); v=exact_objective(variant)
    if r is None and v is None:return 'TIE'
    if r is None:return 'ABLATION_BETTER'
    if v is None:return 'FULL_BETTER'
    if v<r:return 'ABLATION_BETTER'
    if v>r:return 'FULL_BETTER'
    return 'TIE'


def bootstrap_stratified_ci(records, field='delta_jt', draws=2000, seed=20261101):
    # Paired conditional quality difference, equal weight across 24 design strata.
    grouped=defaultdict(list)
    for row in records:
        if row[field]=='': continue
        grouped[(row['topology'],row['robot_count'],row['level'])].append(float(Fraction(row[field])))
    if len(grouped)!=24:
        return None
    rng=random.Random(seed)
    groups=[grouped[k] for k in sorted(grouped)]
    means=[]
    for _ in range(draws):
        estimates=[sum(rng.choice(g) for _ in range(len(g)))/len(g) for g in groups]
        means.append(sum(estimates)/len(estimates))
    means.sort()
    return [means[int(draws*0.025)], means[min(draws-1,int(draws*0.975))]]


def holm_pvalues(p_values):
    items=sorted(p_values.items(),key=lambda item:item[1]); m=len(items)
    out={}; largest=0
    for i,(name,p) in enumerate(items):
        largest=max(largest,min(1.0,(m-i)*p))
        out[name]=largest
    return out


def analyze(project,main,out,stage):
    parent,am,by_id=verify(project,main,out)
    subset=[s for s in am['scenarios'] if (s['repetition']==0 if stage=='pilot' else True)]
    result=[]; tally={v:Counter() for v in EXPECTED_VARIANTS}; missing=[]
    for s in subset:
        sid=s['scenario_id']
        basefile=main/'runs'/f'{sid}--M0'/'record.json'
        base=read_json(basefile)
        if base['record_digest']!=s['baseline_record_digest']:
            raise ValueError('Original baseline was modified: '+sid)
        check_artifacts(basefile.parent,base)
        for variant in EXPECTED_VARIANTS:
            file=out/'runs'/job_id(sid,variant)/'record.json'
            if not file.is_file():
                missing.append(f'{sid}::{variant}')
                continue
            ab=verify_record(file,sid,variant,am,s)
            outcome=paired_comparison(base,ab)
            tally[variant][outcome]+=1
            if ab['status']!='VALID':tally[variant]['NONVALID']+=1
            row=dict(scenario_id=sid,topology=s['topology'],robot_count=s['robot_count'],level=s['level'],
                     repetition=s['repetition'],variant=variant,outcome=outcome,
                     full_status=base['status'],ablation_status=ab['status'],
                     full_jt=base.get('jt_exact'),ablation_jt=ab.get('jt_exact'),
                     full_jl=base.get('jl_exact'),ablation_jl=ab.get('jl_exact'),
                     delta_jt=str(exact_objective(ab)[0]-exact_objective(base)[0]) if exact_objective(ab) is not None and exact_objective(base) is not None else '',
                     full_evals=base['evals'],ablation_evals=ab['evals'],
                     full_seconds=base.get('optimizer_seconds'),ablation_seconds=ab.get('optimizer_seconds'),
                     full_reason=base.get('termination_reason'),ablation_reason=ab.get('termination_reason'))
            result.append(row)
    # Outputs are descriptive until the entire declared stage is completed.
    full_ready=not missing
    p_raw={v:sign_test(tally[v]['ABLATION_BETTER'],tally[v]['FULL_BETTER']) for v in EXPECTED_VARIANTS} if full_ready else {}
    p_holm=holm_pvalues(p_raw) if full_ready and stage=='all' else {}
    rows_by_variant={v:[r for r in result if r['variant']==v] for v in EXPECTED_VARIANTS}
    by_stratum={}
    for v in EXPECTED_VARIANTS:
        bucket=defaultdict(Counter)
        for r in rows_by_variant[v]:
            bucket[(r['topology'],r['robot_count'],r['level'])][r['outcome']]+=1
        by_stratum[v]={'|'.join(map(str,key)):dict(c) for key,c in sorted(bucket.items())}
    summary={'spec_version':SPEC_VERSION,'stage':stage,'ablation_manifest_id':am['manifest_id'],
             'main_manifest_id':parent['manifest_id'],'expected':len(subset)*len(EXPECTED_VARIANTS),
             'completed':len(result),'missing':missing,
             'status':'COMPLETE' if not missing else 'INCOMPLETE',
             'variants':{v:dict(ablation_better=tally[v]['ABLATION_BETTER'],
                                 full_better=tally[v]['FULL_BETTER'],ties=tally[v]['TIE'],
                                 nonvalid=tally[v]['NONVALID'],
                                 sign_test_p_two_sided=p_raw.get(v),holm_corrected_p=p_holm.get(v),
                                 mean_delta_jt_conditional=(sum(float(Fraction(r['delta_jt'])) for r in rows_by_variant[v] if r['delta_jt']) / sum(bool(r['delta_jt']) for r in rows_by_variant[v])) if any(r['delta_jt'] for r in rows_by_variant[v]) else None,
                                 stratified_bootstrap_ci95=bootstrap_stratified_ci(rows_by_variant[v]) if full_ready and stage=='all' else None)
                         for v in EXPECTED_VARIANTS},
             'by_stratum':by_stratum,
             'interpretation':'Secondary post-main ablation. No superiority inference from pilot. Sign-test p-values are exploratory and require multiplicity control; ablation affects search trajectory and number of completed EVALs.'}
    folder=out/'analysis'/stage;folder.mkdir(parents=True,exist_ok=True)
    atomic_json(folder/'summary.json',summary)
    if result:
        atomic_csv(folder/'paired.csv',result,list(result[0]))
    print(json.dumps({k:v for k,v in summary.items() if k!='missing'},ensure_ascii=False,indent=2))
    return summary



def bundle(project,main,out,stage,output):
    # Completeness and individual record integrity must pass before evidence release.
    summary=analyze(project,main,out,stage)
    if summary['status']!='COMPLETE':
        raise ValueError('Cannot bundle incomplete ablation evidence')
    main_manifest=main/'manifest.json'
    frozen=project/'experiments/configs/rc2_main_FROZEN.json'
    selected=[s for s in read_json(out/'ablation_manifest.json')['scenarios']
              if s['repetition']==0 or stage=='all']
    outpath=Path(output).resolve()
    outpath.parent.mkdir(parents=True,exist_ok=True)
    with ZipFile(outpath,'w',ZIP_DEFLATED,compresslevel=6) as z:
        for file in sorted(out.rglob('*')):
            if file.is_file():z.write(file,Path('ablation')/file.relative_to(out))
        z.write(main_manifest,'baseline/main_manifest.json')
        z.write(frozen,'baseline/rc2_main_FROZEN.json')
        for s in selected:
            sid=s['scenario_id']; p=main/'runs'/f'{sid}--M0'/'record.json'
            z.write(p,Path('baseline/records')/f'{sid}--M0.json')
    with ZipFile(outpath) as z:
        assert z.testzip() is None
    print(f'Archive: {outpath}; bytes={outpath.stat().st_size}; SHA-256={file_hash(outpath)}')


def main_cli():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='command',required=True)
    for cmd in ('prepare','run','audit','bundle'):
        x=sub.add_parser(cmd)
        x.add_argument('--main',default='runs/rc2-main')
        x.add_argument('--out',default='runs/rc2-ablation')
        if cmd!='prepare':
            x.add_argument('--stage',choices=('pilot','all'),default='pilot')
        if cmd=='run':x.add_argument('--max-runs',type=int)
        if cmd=='bundle':x.add_argument('--zip',default='RC2_ABLATION_EVIDENCE.zip')
    args=p.parse_args()
    project=Path.cwd().resolve()
    main=Path(args.main).resolve();out=Path(args.out).resolve()
    if args.command=='prepare':
        am=prepare(project,main,out)
        print(f'Prepared {len(am["scenarios"])} matched baseline snapshots; 4 variants; pilot=96 runs, all=960 runs; id={am["manifest_id"]}')
    elif args.command=='run':run(project,main,out,args.stage,args.max_runs)
    elif args.command=='audit':analyze(project,main,out,args.stage)
    else:bundle(project,main,out,args.stage,args.zip)

if __name__=='__main__':
    main_cli()

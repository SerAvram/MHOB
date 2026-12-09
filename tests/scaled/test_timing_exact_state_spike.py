"""Independent byte-level plan baselines from v0.6.2 without coalescing.

These reference hashes were computed from the original code on the same
immutable scenario/catalog JSONs. They are *not* hashes of optimized outputs.
"""
import json
from pathlib import Path
import pytest
from mhbo_warehouse.experiments.core import prepare, run_one, digest, read_json

ROOT=Path(__file__).resolve().parents[2]
REFERENCE={
    ('bottleneck',4,'high'):'0eeaf1257e96229456fbea3de616ec072daa9614a1de73a61c36fef7e9545432',
    ('bottleneck',4,'medium'):'5e06cf49b4ad7c524a6d6f69d267e8a8d9f5da72d2410891cd6956630da8e237',
    ('bypass',4,'high'):'860588ebd69632079a15131ce16141b58fb2e453571b920c2e7ff914ff966171',
    ('bypass',4,'medium'):'6ca79095ca7d8adcc16ee229ffb26fb678b60e9a75d9de047631c56479dafe9a',
    ('grid',4,'medium'):'ad4e4ce6c29e70e5c74675b10da92eaa073989d85f6bb6e673a650f72a1e7f40',
    ('bottleneck',8,'high'):'94b28242ad6251a4712f0e3f3c4656e068540f5bf1ae22eecf03f35f53ff6977',
}


def config(family,n,load):
    c=read_json(ROOT/'experiments/configs/pilot_v061.json')
    c['generators']=[{'family':family,'design':'controlled_v1','robot_counts':[n]}]
    c['contention_targets']=[load]
    c['replicates']=1
    c.update(max_checks=100_000_000,max_reservations=25_000_000,max_evals=16,max_alternatives=1_000_000,
             decoder_limits={'checks':25_000_000,'validator_checks':3_000_000},deadline_seconds=225,timeout_seconds=275)
    return c


@pytest.mark.parametrize('family,n,load',REFERENCE)
def test_original_valid_plan_is_exactly_preserved(tmp_path,family,n,load):
    c=config(family,n,load); inp=tmp_path/'input.json';inp.write_text(json.dumps(c))
    out=tmp_path/'exp';m=prepare(ROOT,inp,out)
    job=next(j for j in m['jobs'] if j['algorithm']=='B')
    ok,rec=run_one(ROOT,out,m,job)
    assert ok and rec['status']=='VALID',rec
    plan=read_json(out/'runs'/job['id']/'plan.json')
    assert digest(plan)==REFERENCE[(family,n,load)]


def test_grid8_high_no_live_label_explosion(tmp_path):
    c=config('grid',8,'high');inp=tmp_path/'input.json';inp.write_text(json.dumps(c))
    out=tmp_path/'exp';m=prepare(ROOT,inp,out)
    job=next(j for j in m['jobs'] if j['algorithm']=='B')
    ok,rec=run_one(ROOT,out,m,job)
    assert ok and rec['status']=='VALID',rec
    raw=read_json(out/'runs'/job['id']/'report.json')
    assert raw['counters']['peak_live_labels']<5_000
    assert raw['counters']['counts']['exact_state_deduplications']>1_000
    assert rec['jt']==62.5 and rec['jl']==214

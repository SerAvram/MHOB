"""No expensive research runs: only deterministic and one-small-CLI integration."""
from copy import deepcopy
import csv
from fractions import Fraction
import json
from pathlib import Path

import pytest

from mhbo_warehouse.experiments.core import (
    read_json, make_scenario, replay_metrics, replay_events, prepare, run,
    verified_manifest, load_records, file_hash,
)
from mhbo_warehouse.experiments.stats import (
    compare, exact_sign_p, wilson, paired_bootstrap, analyze,
)

PROJECT=Path(__file__).resolve().parents[1]


def example(name):
    return read_json(PROJECT/'examples'/name)


def smoke_config():
    return read_json(PROJECT/'experiments/configs/smoke.json')


def test_scenario_replay_is_deterministic_and_source_unchanged():
    source=example('mhbo_corridor.scenario.json')
    saved=deepcopy(source)
    a=make_scenario(source,2,1234,'case')
    b=make_scenario(source,2,1234,'case')
    assert a==b and source==saved
    s=a['snapshot']
    assert len(s['robots'])==2 and len(s['tasks'])==2 and len(s['assignments'])==2
    assert s['graph']==source['snapshot']['graph']
    assert s['resource_map']==source['snapshot']['resource_map']


def test_out_of_range_count():
    with pytest.raises(ValueError):
        make_scenario(example('mhbo_corridor.scenario.json'),9,1,'invalid')


def test_replay_three_robot_reference():
    m=replay_metrics(example('three_robots.B.plan.json'),example('three_robots.scenario.json'))
    assert m['replay_jt']==pytest.approx(12.4)
    assert m['replay_jl']==pytest.approx(18)
    assert m['deliveries']==3
    assert m['makespan_seconds']==pytest.approx(20.8)


def test_events_have_end_before_start_at_same_tick():
    e=replay_events(example('three_robots.B.plan.json'),example('three_robots.scenario.json'))
    for i in range(1,len(e)):
        assert e[i]['tick']>=e[i-1]['tick']
        if e[i]['tick']==e[i-1]['tick'] and e[i-1]['action']=='start':
            assert e[i]['action']!='end'


def test_exact_sign_and_bootstrap():
    assert exact_sign_p(5,0)==pytest.approx(.0625)
    assert exact_sign_p(10,0)==pytest.approx(.001953125)
    assert exact_sign_p(0,0)==1
    assert wilson(0,0)==(None,None)
    z=paired_bootstrap([2,2,2],10,iterations=100)
    assert z['mean']==2 and z['ci95']==[2,2]


def test_feasibility_first_then_quality():
    valid=dict(feasible=True,jt=5,jl=2,jt_exact='5',jl_exact='2')
    fail=dict(feasible=False,jt=None,jl=None)
    better=dict(feasible=True,jt=4,jl=100,jt_exact='4',jl_exact='100')
    equal=dict(feasible=True,jt=5,jl=2,jt_exact='5',jl_exact='2')
    assert compare(valid,fail)==1
    assert compare(fail,valid)==-1
    assert compare(fail,fail)==0
    assert compare(better,valid)==1
    assert compare(valid,equal)==0
    assert compare(valid,better)==-1


def test_exact_objective_can_break_float_tie():
    a=dict(feasible=True,jt=1.0,jl=1.0,jt_exact='100000000000000000/100000000000000001',jl_exact='1')
    b=dict(feasible=True,jt=1.0,jl=1.0,jt_exact='1',jl_exact='1')
    assert compare(a,b)==1


def test_unfrozen_main_config_rejected(tmp_path):
    from mhbo_warehouse.experiments.core import validate_config
    m=read_json(PROJECT/'experiments/configs/main_TEMPLATE_UNFROZEN.json')
    with pytest.raises(ValueError,match='freeze'):
        validate_config(m)


def test_bad_init_budget_rejected():
    from mhbo_warehouse.experiments.core import validate_config
    m=smoke_config()
    m['mhbo_config']['e_init']=m['max_evals']
    with pytest.raises(ValueError,match='Initialization'):
        validate_config(m)


def one_scenario_config(tmp_path):
    s=smoke_config()
    s['templates']=s['templates'][:1]
    f=tmp_path/'config.json'
    f.write_text(json.dumps(s),encoding='utf-8')
    return f


def test_prepare_manifest_and_detect_tampering(tmp_path):
    config=one_scenario_config(tmp_path)
    out=tmp_path/'data'
    m=prepare(PROJECT,config,out)
    assert len(m['jobs'])==3
    assert verified_manifest(PROJECT,out)['manifest_id']==m['manifest_id']
    rel=m['scenarios'][0]['scenario']
    path=out/rel
    path.write_text(path.read_text()+' ',encoding='utf-8')
    with pytest.raises(ValueError,match='input changed'):
        verified_manifest(PROJECT,out)


def test_main_freeze_is_explicit(tmp_path):
    from mhbo_warehouse.experiments.__main__ import main
    p=main(['freeze','--pilot',str(tmp_path/'empty'),
            '--main-config',str(PROJECT/'experiments/configs/main_TEMPLATE_UNFROZEN.json'),
            '--out',str(tmp_path/'new.json'),
            '--decision-note','The pilot must actually be finished first'])
    assert p==2


def test_cli_resume_and_statistical_export(tmp_path):
    config=one_scenario_config(tmp_path)
    out=tmp_path/'data'
    prepare(PROJECT,config,out)
    created,left=run(PROJECT,out,max_runs=1)
    assert (created,left)==(1,2)
    created2,left2=run(PROJECT,out,max_runs=1)
    assert (created2,left2)==(1,1)
    m,records=load_records(PROJECT,out)
    assert all(r['feasible'] for r in records)
    assert len(records)==2
    result=analyze(PROJECT,out)
    assert result['incomplete'] and result['finished_runs']==2
    assert (out/'analysis'/'runs.csv').exists()
    first=out/'runs'/m['jobs'][0]['id']
    assert (first/'scheduled_events.csv').exists()
    with (first/'scheduled_events.csv').open() as f:
        assert sum(1 for _ in csv.DictReader(f))>0
    # Corrupting a completed plan is caught before a skipped resume.
    (first/'plan.json').write_text('{}',encoding='utf-8')
    with pytest.raises(ValueError,match='Run artifact changed'):
        run(PROJECT,out,max_runs=1)

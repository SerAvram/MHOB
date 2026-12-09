from copy import deepcopy
import json
from pathlib import Path
import pytest
from mhbo_warehouse.experiments.core import read_json,atomic_json,prepare,run,load_records,verified_manifest,validate_config
from mhbo_warehouse.experiments.scaled import matrix
from mhbo_warehouse.experiments.stats import analyze
from mhbo_warehouse.experiments.__main__ import main

ROOT=Path(__file__).resolve().parents[2]

def config(): return read_json(ROOT/'experiments/configs/extended_smoke.json')


def one_config():
    c=config();c['generators']=[dict(family='bypass',robot_counts=[4])];return c


@pytest.mark.parametrize('name,scenarios,jobs',[('extended_smoke',3,9),('extended_pilot',24,72),('extended_main_TEMPLATE_UNFROZEN',90,270),('stress_TEMPLATE_UNFROZEN',4,12)])
def test_matrix_counts(name,scenarios,jobs):
    c=read_json(ROOT/'experiments/configs'/f'{name}.json')
    assert len(list(matrix(c)))==scenarios
    assert len(list(matrix(c)))*3==jobs


def test_phase_seed_namespaces_disjoint():
    groups=[]
    for name in ('extended_smoke','extended_pilot','extended_main_TEMPLATE_UNFROZEN','stress_TEMPLATE_UNFROZEN'):
        c=read_json(ROOT/'experiments/configs'/f'{name}.json'); groups.append({(s['scenario_seed'],s['optimizer_seed']) for s in matrix(c)})
    for i,a in enumerate(groups):
        for b in groups[i+1:]: assert not a&b


@pytest.mark.parametrize('name',['extended_main_TEMPLATE_UNFROZEN','stress_TEMPLATE_UNFROZEN'])
def test_unfrozen_large_runs_rejected(name):
    with pytest.raises(ValueError,match='freeze'): validate_config(read_json(ROOT/'experiments/configs'/f'{name}.json'))


def test_bounded_prepare_and_manifest_integrity(tmp_path):
    c=one_config();p=tmp_path/'c.json';atomic_json(p,c)
    m=prepare(ROOT,p,tmp_path/'run');s=m['scenarios'][0]
    assert s['preparation_status']=='VALID'
    assert s['fraction_at_least_two']==1
    assert len(m['jobs'])==3 and s['robot_count']==4
    assert verified_manifest(ROOT,tmp_path/'run')==m
    assert main(['--project',str(ROOT),'inspect-scenarios','--out',str(tmp_path/'run')])==0
    Path(tmp_path/'run'/s['scenario']).write_text('{}')
    with pytest.raises(ValueError,match='changed'): verified_manifest(ROOT,tmp_path/'run')


@pytest.mark.parametrize('failure',['budget','timeout'])
def test_prepare_failures_retained_run_resume_analyze(tmp_path,failure):
    c=one_config()
    if failure=='budget': c['preparation']['max_checks']=0
    else: c['preparation']['timeout_seconds']=.000001
    p=tmp_path/'c.json';atomic_json(p,c);out=tmp_path/'run'
    m=prepare(ROOT,p,out);s=m['scenarios'][0]
    assert s['preparation_status']==('SEARCH_LIMIT' if failure=='budget' else 'TIMEOUT')
    assert s['catalog'] is None and len(m['jobs'])==3
    assert run(ROOT,out,max_runs=1)==(1,2)
    a=analyze(ROOT,out); assert a['incomplete'] and a['preparation_failures']==1
    assert run(ROOT,out)==(2,0)
    assert run(ROOT,out)==(0,0)
    m,rs=load_records(ROOT,out)
    assert all(not r['feasible'] and r['evals']==0 and r['jt'] is None for r in rs)
    a=analyze(ROOT,out);assert not a['incomplete'] and a['finished_runs']==3
    text=(out/'analysis/runs.csv').read_text();assert 'PREPARATION_' in text and 'potential_peak' in text


def test_v2_strata_keep_robot_counts_separate(tmp_path):
    c=one_config();c['generators'][0]['robot_counts']=[4,8];c['preparation']['max_checks']=0
    p=tmp_path/'c.json';atomic_json(p,c);out=tmp_path/'r';prepare(ROOT,p,out);run(ROOT,out)
    a=analyze(ROOT,out)
    assert len(a['stratified_statistics'])==6
    assert {s['robot_count'] for s in a['paired_comparisons']}=={4,8}
    assert 'jt_mean_success_only' not in a


@pytest.mark.parametrize('field,value',[('timeout_seconds',float('inf')),('max_checks',-1),('combinations',True)])
def test_bad_preparation_caps(field,value):
    c=config();c['preparation'][field]=value
    with pytest.raises(ValueError): validate_config(c)


def test_real_paired_cli_shared_catalog_resume_and_independent_validation(tmp_path):
    c=one_config();c['contention_targets']=['low'];c['deadline_seconds']=10;c['timeout_seconds']=15
    p=tmp_path/'c.json';atomic_json(p,c);out=tmp_path/'r';m=prepare(ROOT,p,out)
    assert run(ROOT,out,max_runs=1)==(1,2)
    assert analyze(ROOT,out)['incomplete']
    assert run(ROOT,out)==(2,0)
    assert run(ROOT,out)==(0,0)
    _,records=load_records(ROOT,out)
    assert len(records)==3 and all(r['feasible'] for r in records),records
    assert len({r['catalog_id'] for r in records})==1
    assert len({r['scenario_sha256'] for r in records})==1
    for r in records:
        vr=read_json(out/'runs'/r['id']/'validator.stdout.txt')
        assert vr['status']=='VALID'
    assert main(['--project',str(ROOT),'audit','--out',str(out)])==0
    summary=analyze(ROOT,out);assert not summary['incomplete']
    assert len(summary['paired_comparisons'])==3


def test_freeze_gate_and_stress_contract(tmp_path,monkeypatch):
    import mhbo_warehouse.experiments.__main__ as cli
    pilot=dict(phase='pilot',incomplete=False,finished_runs=72,manifest_id='test-pilot',preparation_failures=0)
    monkeypatch.setattr(cli,'analyze',lambda *a:pilot)
    out=tmp_path/'frozen.json'
    args=['--project',str(ROOT),'freeze','--pilot','unused','--main-config',str(ROOT/'experiments/configs/stress_TEMPLATE_UNFROZEN.json'),'--out',str(out),'--decision-note','Review pilot limits and freeze before separate stress diagnostics.']
    assert main(args)==0
    validate_config(read_json(out))
    pilot['preparation_failures']=1
    assert main(args)==2


def test_catalog_search_cap_does_not_become_invalid_input(tmp_path):
    c=one_config();c['preparation']['route_expansions']=0
    p=tmp_path/'c.json';atomic_json(p,c);m=prepare(ROOT,p,tmp_path/'r')
    assert m['scenarios'][0]['preparation_status']=='SEARCH_LIMIT'


def test_record_tampering_cannot_change_failure_to_success(tmp_path):
    c=one_config();c['preparation']['max_checks']=0
    p=tmp_path/'c.json';atomic_json(p,c);out=tmp_path/'r';m=prepare(ROOT,p,out);run(ROOT,out,1)
    record=out/'runs'/m['jobs'][0]['id']/'record.json'
    r=read_json(record);r['feasible']=True;atomic_json(record,r)
    with pytest.raises(ValueError,match='integrity'):load_records(ROOT,out)
    with pytest.raises(ValueError,match='integrity'):run(ROOT,out)

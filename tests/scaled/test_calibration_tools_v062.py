"""Audit and preflight tools never select experiments by JT or JL."""
import json
from pathlib import Path
import sys
import pytest
from mhbo_warehouse.experiments.core import prepare, read_json, verified_manifest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'tools'))
from calibration_support_v062 import _proposal,_report,_check_config
from create_calibration_config_v062 import main as create_main
from run_selected_baselines_v062 import main as run_baselines_main


def small_config():
    c=read_json(ROOT/'experiments/configs/pilot_v061.json')
    c['generators']=[dict(family='bottleneck',design='controlled_v1',robot_counts=[4])]
    c['contention_targets']=['low']
    c['replicates']=1
    return c


def test_recommendation_only_baseline_and_missing_strata():
    manifest={'manifest_id':'digest','config':{'max_evals':16},'scenarios':[
        {'topology':'grid','robot_count':8,'contention_target':'high'},
        {'topology':'bottleneck','robot_count':4,'contention_target':'medium'},
    ]}
    data={'rows':[
        {'topology':'grid','robot_count':8,'mission_load_regime':'high','algorithm':'B','status':'VALID','resource_checks':4000000,'reservations':700000,'optimizer_seconds':10.0,'jt':500},
        {'topology':'grid','robot_count':8,'mission_load_regime':'high','algorithm':'M0','status':'VALID','resource_checks':100000,'reservations':1000,'optimizer_seconds':0.1,'jt':1},
    ]}
    rec=_proposal(data,manifest)
    q=next(i for i in rec['recommendations'] if i['topology']=='grid')
    assert q['status']=='PROVISIONAL_NOT_VALIDATED'
    assert q['suggested_max_checks']==96000000
    assert q['suggested_max_reservations']==17000000
    assert q['suggested_deadline_seconds']==240
    assert next(i for i in rec['recommendations'] if i['topology']=='bottleneck')['status']=='MISSING_VALID_BASELINE'


def test_depth_requires_completed_cycle_and_post_init(tmp_path):
    manifest={'manifest_id':'digest','source_digest':'source','config':{'max_checks':10000000,'max_reservations':10000000,'max_evals':16,'deadline_seconds':100,'mhbo_config':{'p_max':4},'abc_config':{'n_sources':4}},'jobs':[
        {'id':'s--M0','scenario_id':'s','algorithm':'M0'}, {'id':'s--DABC','scenario_id':'s','algorithm':'D-ABC'}
    ]}
    records=[{'id':'s--M0','status':'VALID','feasible':True,'algorithm':'M0','evals':5,'resource_checks':100,'reservations':20,'robot_count':4,'topology':'grid','contention_target':'high'},
             {'id':'s--DABC','status':'VALID','feasible':True,'algorithm':'D-ABC','evals':5,'resource_checks':110,'reservations':25,'robot_count':4,'topology':'grid','contention_target':'high'}]
    for j in manifest['jobs']:
        folder=tmp_path/'runs'/j['id']; folder.mkdir(parents=True)
        payload={'initial_population_size':4,'flights':[{'completed':True}], 'initial_sources':4,'search_counts':{'cycles_completed':0,'cycles_started':1},
                 'evaluations':[{'phase':'initialization','status':'VALID'}]*4+[{'phase':'brood','status':'VALID'}],
                 'counters':{'counts':{}}, 'status':'VALID'}
        (folder/'report.json').write_text(json.dumps(payload),encoding='utf-8')
    r=_report(tmp_path,manifest,records)
    assert r['rows'][0]['depth']=='OPERATOR_COVERAGE_OBSERVED'
    assert r['rows'][1]['depth']=='SEARCH_NOT_DEMONSTRATED'


def test_contract_timeout_guard():
    c=small_config();c['timeout_seconds']=c['deadline_seconds']+5
    assert any('timeout' in x for x in _check_config(c))


def test_create_separate_calibration_config(tmp_path):
    file=tmp_path/'calibration.json'
    args=['--template',str(ROOT/'experiments/configs/pilot_v061.json'),'--output',str(file),'--robot-count','8','--families','grid','bypass','--regime','high',
          '--max-checks','90000000','--max-reservations','20000000','--max-evals','16',
          '--decoder-checks','25000000','--decoder-validator-checks','2000000',
          '--deadline','250','--timeout','300']
    assert create_main(args)==0
    conf=read_json(file)
    assert conf['decoder_limits']=={'checks':25000000,'validator_checks':2000000}
    assert len(conf['generators'])==2
    with pytest.raises(SystemExit):create_main(args)  # No overwrite


def test_run_baselines_uses_frozen_manifest_and_no_meta(tmp_path):
    c=small_config();p=tmp_path/'c.json';p.write_text(json.dumps(c),encoding='utf-8')
    out=tmp_path/'r';prepare(ROOT,p,out)
    assert run_baselines_main(['--project',str(ROOT),'--out',str(out),'--topology','bottleneck','--robot-count','4','--max-new','1'])==0
    assert (out/'runs'/'bottleneck-n4-low-r000--B'/'record.json').exists()
    assert not (out/'runs'/'bottleneck-n4-low-r000--M0'/'record.json').exists()
    assert verified_manifest(ROOT,out)['config']==c

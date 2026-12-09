"""RC2 preregistration guards and statistical reproducibility."""
from copy import deepcopy
from pathlib import Path
import sys
import pytest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'tools'))
from rc2_protocol import check_configs, pilot_gate, EXPECTED_BUDGET
from rc2_main_analysis import holm_adjust,stats_for,balanced_stratified_bootstrap,calculate
from mhbo_warehouse.experiments.core import read_json,source_digest

PILOT=ROOT/'experiments/configs/rc2_pilot_UNFROZEN.json'
MAIN=ROOT/'experiments/configs/rc2_main_TEMPLATE_UNFROZEN.json'


def pair():return read_json(PILOT),read_json(MAIN)

def test_preregistration_valid():
    p,m=pair()
    assert check_configs(p,m)==[]
    assert source_digest(ROOT)=='4f70bb2481c9adc40a2e93ba0b59b3c68e1724c0845d2ae4f123a5b973920a17'

@pytest.mark.parametrize('key,wrong',[
    ('max_checks',299_999_999),('max_evals',24),('deadline_seconds',450),
    ('max_alternatives',9_000_000),('max_reservations',30_000_000),
    ('r_max',0),('timeout_seconds',600)])
def test_reject_changed_shared_budget(key,wrong):
    p,m=pair();m[key]=wrong
    assert any(key in x for x in check_configs(p,m))


def test_reject_unpaired_algorithm_budget():
    p,m=pair();m['mhbo_config']['e_init']=8
    assert any('initialization' in x for x in check_configs(p,m))


def test_reject_fake_freeze():
    p,m=pair();m['freeze']={'pilot_manifest_id':'fake'}
    assert any('freeze' in x for x in check_configs(p,m))


def test_reject_missing_topology():
    p,m=pair();p['generators'].pop()
    assert any('matrix' in x for x in check_configs(p,m))


def test_reject_seed_overlap():
    p,m=pair();m['scenario_seed_base']=p['scenario_seed_base']
    assert any('Seed namespaces' in x or 'scenario seeds overlap' in x for x in check_configs(p,m))


def test_reject_mislabeled_mission_regime():
    p,m=pair();m['contention_targets']=['high']
    assert any('mission-load' in x or 'matrix' in x for x in check_configs(p,m))


def test_holm_simple_order_and_ties():
    assert holm_adjust([])==[]
    assert holm_adjust([.03,.001,.02])==pytest.approx([.04,.003,.04])
    assert holm_adjust([1.,1.])==[1.,1.]


def test_stats_preserve_invalid_pair():
    valid=lambda jt: {'feasible':True,'jt':jt}
    invalid={'feasible':False,'jt':None}
    rows=[(1,valid(1),valid(2)),(-1,valid(3),valid(2)),(1,valid(2),invalid),
          (0,invalid,invalid)]
    result=stats_for(rows)
    assert (result['a_wins'],result['b_wins'],result['ties'],result['both_valid'])==(2,1,1,2)
    assert result['exact_two_sided_sign_p']==1.0


def test_bootstrap_missing_stratum_not_imputed():
    x={('a',4,'medium'):[(1,{'jt':2,'feasible':True},{'jt':3,'feasible':True})],
       ('b',8,'high'):[(0,{'jt':None,'feasible':False},{'jt':None,'feasible':False})]}
    assert balanced_stratified_bootstrap(x)['status']=='INSUFFICIENT_BOTH_VALID_PAIRS'


def test_main_analysis_rejects_incomplete():
    with pytest.raises(ValueError,match='incomplete'):
        calculate({'schema_version':2,'phase':'main','config':{'freeze':{'pilot_manifest_id':'x'}},
                   'scenarios':[], 'jobs':[]}, [])


def test_main_statistics_includes_failures_and_balanced_strata():
    from rc2_main_analysis import calculate
    scenarios=[];jobs=[];records=[]
    for family in ('bottleneck','grid','bypass','multi_zone'):
        for count in (4,8,12):
            for regime in ('medium','high'):
                for rep in range(10):
                    sid=f'{family}-n{count}-{regime}-r{rep:03d}'
                    scenarios.append({'scenario_id':sid,'topology':family,'robot_count':count,
                                      'contention_target':regime,'preparation_status':'VALID'})
                    for alg in ('B','M0','D-ABC'):
                        jobs.append({'scenario_id':sid,'algorithm':alg})
                        # A single known invalid M0 pair must survive into the test.
                        feasible=not (sid=='bottleneck-n4-medium-r000' and alg=='M0')
                        records.append({'scenario_id':sid,'algorithm':alg,'status':'VALID' if feasible else 'INVALID_OR_FAILED',
                                        'feasible':feasible,'jt':1.0 if feasible else None,
                                        'jl':1.0 if feasible else None,
                                        'resource_checks':10,'reservations':2,'termination_reason':None})
    manifest={'schema_version':2,'phase':'main','scenarios':scenarios,'jobs':jobs,
              'source_digest':'x','manifest_id':'m','config':{'freeze':{'pilot_manifest_id':'p'}}}
    report=calculate(manifest,records)
    assert report['completed_runs']==720
    assert report['status_counts']['M0:INVALID_OR_FAILED']==1
    assert report['global_comparisons']['M0_vs_D-ABC']['b_wins']==1
    assert len(report['stratified_comparisons'])==72
    assert report['observed_contention_counts']['unknown']==240

"""Gate contract: VALID plan alone cannot imply metaheuristic search depth."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2] / 'tools'))
from prevm_coverage_gate import assess

def row(sid,alg,depth,valid_init=4,required=4):
    return {'scenario_id':sid,'algorithm':alg,'status':'VALID',
            'depth':depth,'model_valid_not_search_complete':depth not in ('BASELINE_VALID','OPERATOR_COVERAGE_OBSERVED'),
            'initial_valid_evals':valid_init,'initial_required':required}

def mat():
    return {'jobs':[{'scenario_id':'s','algorithm':alg} for alg in ['B','M0','D-ABC']]}

def test_full_coverage_accepted():
    report={'rows':[row('s','B','BASELINE_VALID'),row('s','M0','OPERATOR_COVERAGE_OBSERVED'),row('s','D-ABC','OPERATOR_COVERAGE_OBSERVED')]}
    assert assess(mat(),report)==[]

def test_valid_without_cycle_is_rejected():
    report={'rows':[row('s','B','BASELINE_VALID'),row('s','M0','OPERATOR_COVERAGE_OBSERVED'),row('s','D-ABC','SEARCH_NOT_DEMONSTRATED')]}
    assert any('D-ABC' in p for p in assess(mat(),report))

def test_missing_run_rejected():
    report={'rows':[row('s','B','BASELINE_VALID')]}
    assert any('missing' in p for p in assess(mat(),report))

def test_initialization_without_four_valid_rejected():
    report={'rows':[row('s','B','BASELINE_VALID'),row('s','M0','OPERATOR_COVERAGE_OBSERVED',2),row('s','D-ABC','OPERATOR_COVERAGE_OBSERVED')]}
    assert any('initialization' in p for p in assess(mat(),report))

"""Configuration-only ablation invariants; independent of VM evidence files."""
import importlib.util
from pathlib import Path
from fractions import Fraction
import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('rc2_ablation_tested', ROOT/'tools/rc2_ablation.py')
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


def record(status='VALID', jt='4/1', jl='9'):
    return dict(status=status,feasible=(status=='VALID'),jt_exact=jt,jl_exact=jl)


def test_version_and_original_integrity():
    assert a.SOURCE_DIGEST == '4f70bb2481c9adc40a2e93ba0b59b3c68e1724c0845d2ae4f123a5b973920a17'
    assert a.FROZEN_SHA == '62e38aa8cd8a96d6f197d2be7ab84debe0852372f589c44df09f908392a3eda8'


@pytest.mark.parametrize('variant,field,value',[
    ('no_workers','worker_evals',0),
    ('mutation_p0','mutation_probability',0.0),
    ('no_repair','r_max',0),
    ('no_refill','e_fill',0),
])
def test_variant_one_field_only(variant,field,value):
    assert a.VARIANTS[variant][:2] == (field,value)
    assert len({x[0] for x in a.VARIANTS.values()}) == 4


def test_exact_objective_fraction():
    assert a.exact_objective(record(jt='37/8',jl='0.001')) == (Fraction(37,8), Fraction(1,1000))


def test_exact_objective_nonvalid():
    assert a.exact_objective(record(status='INFEASIBLE')) is None


@pytest.mark.parametrize('base,ab,want',[
    (record(),record(),'TIE'),
    (record(jt='2'),record(jt='3'),'FULL_BETTER'),
    (record(jt='3'),record(jt='2'),'ABLATION_BETTER'),
    (record(jt='3',jl='2'),record(jt='3',jl='5'),'FULL_BETTER'),
    (record(jt='3',jl='5'),record(jt='3',jl='2'),'ABLATION_BETTER'),
    (record(),record(status='SEARCH_LIMIT'),'FULL_BETTER'),
    (record(status='SEARCH_LIMIT'),record(),'ABLATION_BETTER'),
    (record(status='SEARCH_LIMIT'),record(status='NO_FEASIBLE_CANDIDATE'),'TIE'),
])
def test_lexicographic_comparison(base,ab,want):
    assert a.paired_comparison(base,ab)==want


@pytest.mark.parametrize('w,l,expected',[(0,0,1),(1,0,1),(2,0,0.5),(5,7,0.7744140625),(9,1,0.021484375)])
def test_sign_test(w,l,expected):
    assert a.sign_test(w,l)==pytest.approx(expected)


def test_holm_monotonic_and_capped():
    result=a.holm_pvalues({'a':0.001,'b':0.02,'c':0.04,'d':0.8})
    assert result['a']==pytest.approx(0.004)
    assert result['b']==pytest.approx(0.06)
    assert result['c']==pytest.approx(0.08)
    assert result['d']==pytest.approx(0.8)


def test_deterministic_bootstrap_24_strata():
    rows=[]
    for i in range(24):
        rows.append(dict(topology=str(i//6),robot_count=(i//2)%3,level=str(i%2),delta_jt='1/2'))
    a1=a.bootstrap_stratified_ci(rows,draws=200,seed=123)
    a2=a.bootstrap_stratified_ci(rows,draws=200,seed=123)
    assert a1==a2==[0.5,0.5]


def test_missing_strata_blocks_bootstrap():
    assert a.bootstrap_stratified_ci([dict(topology='grid',robot_count=4,level='high',delta_jt='1')]) is None


def test_job_id_retain_scenario_identity():
    assert a.job_id('grid-n12-high-r000','no_workers')=='grid-n12-high-r000--no_workers'


def test_manifest_digest_detects_change():
    obj={'a':1,'b':[2,3]}
    assert a.digest(obj)!=a.digest({'a':1,'b':[3,2]})

"""v0.6.1 design contract; purely pre-optimizer checks and immutable legacy evidence."""
from copy import deepcopy
from pathlib import Path
from mhbo_warehouse.scenarios import generate_scenario
from mhbo_warehouse.scenarios.topologies import FAMILIES
from mhbo_warehouse.experiments.core import digest, read_json, validate_config
from mhbo_warehouse.io.schemas import decode
from mhbo_warehouse.domain.snapshots import PlanningSnapshot
from mhbo_warehouse.planning.budgets import SearchBudget
from mhbo_warehouse.planning.context import prepare_context
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.scenarios.geometry import validate_geometry
from mhbo_warehouse.scenarios.diagnostics import inspect_catalogs
from mhbo_warehouse.experiments.scaled import matrix
import pytest

ROOT=Path(__file__).resolve().parents[2]

# Digests obtained independently from the original user-supplied v0.6.0 ZIP.
LEGACY_SHA={
    'grid':'5ab42244378038f6eefa0a72e709aa670d591a2e979e5d1538e398c9de1296e0',
    'bypass':'70f5d2d849f12ebefaaf3c01265dc607ee422b956235339846e1b885ac30bcbc',
    'multi_zone':'c20f379c151a2fda8c05986f380ace20dff57b87bc5f3d966537ae8224cf90ca',
    'bottleneck':'64781cf27a0c42317d354ff84ccf4ba666d5bd39d7f7afe026775915306feeee',
}

@pytest.mark.parametrize('family',FAMILIES)
def test_legacy_generation_is_byte_compatible(family):
    assert digest(generate_scenario(family,8,'high',123))==LEGACY_SHA[family]

@pytest.mark.parametrize('family',FAMILIES)
def test_controlled_seed_is_deterministic_and_geometry_is_valid(family):
    body=generate_scenario(family,8,'high',123,design='controlled_v1')
    assert digest(body)==digest(generate_scenario(family,8,'high',123,design='controlled_v1'))
    snap=decode(body['snapshot'],PlanningSnapshot)
    b=SearchBudget(max_checks=2000000)
    context=prepare_context(snap,b)
    validate_geometry(snap,b)
    result=generate_catalogs(snap,b,8,context=context)
    assert result.status=='VALID',result.issues
    assert len(result.catalogs.robots)==8
    diagnostics=inspect_catalogs(snap,result.catalogs)
    assert 0<=diagnostics['critical_zone_users_fraction']<=1
    assert 0<=diagnostics['critical_zone_distinct_users']<=8
    assert set(diagnostics['zone_user_counts'])=={z.id for z in snap.resource_map.zones}
    if family in ('grid','multi_zone'):
        n_stages=3 if family=='multi_zone' else 2
        cross=[e for e in snap.graph.edges if e.source.startswith('C') and e.target.startswith('C') and e.source[1]!=e.target[1]]
        assert len(cross)==n_stages*2
        assert all(any(e.id in z.edges for z in snap.resource_map.zones) for e in cross)
        assert diagnostics['critical_zone_users_fraction']==1
    if family=='bypass':
        assert diagnostics['fraction_at_least_two']==1
        zone_edges={e for z in snap.resource_map.zones for e in z.edges}
        for rc in result.catalogs.robots:
            short=[r.length for r in rc.routes if zone_edges.intersection(r.edges)]
            detour=[r.length for r in rc.routes if not zone_edges.intersection(r.edges)]
            assert short and detour and min(short)<min(detour)

@pytest.mark.parametrize('key',["mhbo_config","abc_config"])
def test_scaled_mismatched_repair_is_rejected(key):
    config=read_json(ROOT/'experiments/configs/pilot_v061.json')
    config[key]['r_max']=0
    with pytest.raises(ValueError,match='r_max'):
        validate_config(config)

@pytest.mark.parametrize('invalid',[True,-1,1.0])
def test_scaled_invalid_global_repair_is_rejected(invalid):
    config=read_json(ROOT/'experiments/configs/pilot_v061.json')
    config['r_max']=invalid
    with pytest.raises(ValueError,match='r_max'):
        validate_config(config)

@pytest.mark.parametrize('name,count',[('smoke_v061.json',3),('pilot_v061.json',32),('extended_main_v061_TEMPLATE_UNFROZEN.json',360),('stress_v061_TEMPLATE_UNFROZEN.json',4)])
def test_v061_matrix(name,count):
    c=read_json(ROOT/'experiments/configs'/name)
    assert len(list(matrix(c)))==count
    if c['phase'] not in ('main','stress'): validate_config(c)
    else:
        with pytest.raises(ValueError,match='freeze'):
            validate_config(c)

@pytest.mark.parametrize('bad',["invalid","controlled_v2"])
def test_invalid_design_is_rejected(bad):
    with pytest.raises(ValueError,match='design'):
        generate_scenario('grid',4,'high',123,design=bad)

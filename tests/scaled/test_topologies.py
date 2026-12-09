from dataclasses import replace
from decimal import Decimal
from pathlib import Path
import json
import os
import subprocess
import sys

import pytest
from mhbo_warehouse.scenarios import generate_scenario,FAMILIES
from mhbo_warehouse.scenarios.geometry import validate_geometry,segment_distance2
from mhbo_warehouse.scenarios.diagnostics import inspect_catalogs
from mhbo_warehouse.io.schemas import decode,encode
from mhbo_warehouse.domain.snapshots import PlanningSnapshot
from mhbo_warehouse.domain.plans import ResourceOperation as O,OperationKind as K,RobotTemporalPlan,FleetTemporalPlan
from mhbo_warehouse.planning.context import prepare_context
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.planning.budgets import SearchBudget
from mhbo_warehouse.validation.validator import validate
from mhbo_warehouse.errors import ModelError
from mhbo_warehouse.experiments.core import canonical


def snapshot(family,n=4,target='high',seed=42):
    return decode(generate_scenario(family,n,target,seed)['snapshot'],PlanningSnapshot)


@pytest.mark.parametrize('family',FAMILIES)
@pytest.mark.parametrize('count',[4,8,12])
def test_complete_geometry_context_and_actual_catalogs(family,count):
    s=snapshot(family,count); b=SearchBudget(max_checks=2000000)
    context=prepare_context(s,b); validate_geometry(s,b)
    assert len(s.robots)==len(s.tasks)==len(s.assignments)==count
    assert len({r.parking for r in s.robots})==count
    c=generate_catalogs(s,b,4,context=context)
    assert c.status=='VALID',c.issues
    assert c.catalogs.snapshot_fingerprint==context.fingerprint
    d=inspect_catalogs(s,c.catalogs)
    assert d['active_missions']==count
    if family=='bypass': assert d['fraction_at_least_two']>=.5
    if family in ('grid','bottleneck'): assert d['shared_route_fraction']>0
    assert len(s.resource_map.zones)>= (2 if family in ('grid','multi_zone') else 1)


@pytest.mark.parametrize('family',FAMILIES)
def test_contention_independent_of_count_and_geometry(family):
    bodies=[generate_scenario(family,8,target,17)['snapshot'] for target in ('low','medium','high')]
    assert all(len(s['robots'])==8 for s in bodies)
    assert bodies[0]['graph']==bodies[1]['graph']==bodies[2]['graph']
    assert bodies[0]['resource_map']==bodies[1]['resource_map']==bodies[2]['resource_map']
    assert [sum(t['delivery'].startswith('D') for t in s['tasks']) for s in bodies]==[2,4,8]


@pytest.mark.parametrize('family',FAMILIES)
def test_stable_seed_changes_physical_assignments(family):
    a=generate_scenario(family,8,'high',4); b=generate_scenario(family,8,'high',4); c=generate_scenario(family,8,'high',5)
    assert canonical(a)==canonical(b)
    assert a['snapshot']['tasks']!=c['snapshot']['tasks'] or a['snapshot']['graph']!=c['snapshot']['graph']


def test_hash_seed_reproducibility():
    script="from mhbo_warehouse.scenarios import generate_scenario; from mhbo_warehouse.experiments.core import digest; print(digest(generate_scenario('bypass',8,'medium',123)))"
    results=[subprocess.check_output([sys.executable,'-c',script],env=dict(os.environ,PYTHONHASHSEED=x)) for x in ('1','999')]
    assert results[0]==results[1]


@pytest.mark.parametrize('family,count',[(f,4) for f in FAMILIES]+[('multi_zone',8)])
def test_full_explicit_plan_independently_validated(family,count):
    # A serial witness, NOT a hidden scheduling algorithm or optimizer baseline.
    s=snapshot(family,count,'low',42); c=generate_catalogs(s,SearchBudget(),4).catalogs
    clock=0; plans=[]
    for rc in c.robots:
        robot=next(r for r in s.robots if r.id==rc.robot_id); ops=[]
        def add(kind,a,b,**kw): ops.append(O(str(len(ops)),kind,a,b,**kw))
        add(K.PICKUP,0,0,vertex=robot.vertex,task_id=robot.task_id)
        if clock: add(K.WAIT,0,clock,vertex=robot.vertex)
        for index,st in enumerate(rc.routes[0].steps):
            for kind,duration in (() if index==0 else st.services):
                add(K(kind),clock,clock+duration,vertex=st.vertex,task_id=robot.task_id);clock+=duration
            if st.turn_ticks:
                add(K.TURN,clock,clock+st.turn_ticks,vertex=st.vertex,target_orientation=st.orientation);clock+=st.turn_ticks
            if st.edge_id:
                add(K.MOVE,clock,clock+st.travel_ticks,edge_id=st.edge_id);clock+=st.travel_ticks
        add(K.PARK,clock,None,vertex=robot.parking)
        plans.append(RobotTemporalPlan(robot.id,tuple(ops)))
    plan=FleetTemporalPlan(s.id,s.context_version,'serial-witness',tuple(plans))
    before=encode(s); result=validate(s,plan)
    assert result.status=='VALID',result.issues
    assert encode(s)==before
    assert len(result.metrics.delivery_ticks)==count


def test_broken_geometry_rejected():
    s=snapshot('grid'); vertices=(replace(s.graph.vertices[0],free_radius=Decimal('.01')),)+s.graph.vertices[1:]
    with pytest.raises(ModelError,match='turning disc'):
        validate_geometry(replace(s,graph=replace(s.graph,vertices=vertices)),SearchBudget())


def test_missing_buffer_rejected():
    s=snapshot('bypass'); z=s.resource_map.zones[0]
    broken=replace(s,resource_map=replace(s.resource_map,zones=(replace(z,exit_buffers=(s.robots[0].parking,)),)))
    with pytest.raises(ModelError,match='buffer'): validate_geometry(broken,SearchBudget())


def test_capsule_crossing_and_parallel_distance():
    def p(x,y):return Decimal(x),Decimal(y)
    assert segment_distance2(p(0,0),p(2,2),p(0,2),p(2,0))==0
    assert segment_distance2(p(0,0),p(2,0),p(0,2),p(2,2))==4


@pytest.mark.parametrize('args',[('unknown',4,'high',1),('grid',0,'high',1),('grid',25,'high',1),('grid',4,'rho',1),('grid',4,'low',-1)])
def test_bad_generator_arguments(args):
    with pytest.raises(ValueError): generate_scenario(*args)


@pytest.mark.parametrize('seed',[4,17,42])
def test_bypass_is_physically_longer_than_critical_route(seed):
    s=snapshot('bypass',8,'high',seed);c=generate_catalogs(s,SearchBudget(max_checks=2000000),8).catalogs
    zone_edges={e for z in s.resource_map.zones for e in z.edges}
    for rc in c.robots:
        short=[r.length for r in rc.routes if zone_edges.intersection(r.edges)]
        detour=[r.length for r in rc.routes if not zone_edges.intersection(r.edges)]
        assert short and detour and min(short)<min(detour)

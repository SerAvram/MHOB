"""Pre-VM locked-prefix differential tests against frozen v0.6.2 TIMING.

Includes a pinned copy of v0.6.2 reference TIMING outside production src.
The legacy implementation is loaded under a unique module name. Only
`decoder_d0.timing` is patched; snapshot/catalog/evaluator are shared.
"""
from dataclasses import replace
from decimal import Decimal as D
import importlib.util
import hashlib
import sys
from pathlib import Path

import pytest
from mhbo_warehouse.domain.plans import ResourceOperation as O, OperationKind as K
from mhbo_warehouse.domain.robots import BoundaryState, TaskPhase as P, RobotMode as M
from mhbo_warehouse.domain.snapshots import LockedPrefix
from mhbo_warehouse.planning.budgets import SearchBudget
from mhbo_warehouse.planning.baseline import plan_baseline
from mhbo_warehouse.io.schemas import encode
from mhbo_warehouse.validation.validator import validate
import mhbo_warehouse.planning.decoder_d0 as d0

FROZEN = Path(__file__).resolve().parents[1] / 'reference' / 'timing_v062_legacy.py'


def legacy_timing():
    assert FROZEN.is_file(), f'Legacy source is required for independent differential audit: {FROZEN}'
    assert hashlib.sha256(FROZEN.read_bytes()).hexdigest() == '30edf1a13c5384dc0578faad20cf8be9af16b2418e1f003925d48bbfc3710fca', 'Reference TIMING source was changed'
    name = 'mhbo_warehouse.planning.timing_prevm_legacy'
    spec = importlib.util.spec_from_file_location(name, FROZEN)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module.timing


@pytest.fixture(scope='module')
def legacy():
    return legacy_timing()


def compare(snapshot, legacy, monkeypatch):
    orig = d0.timing
    outcomes = []
    try:
        for impl in (legacy, orig):
            monkeypatch.setattr(d0, 'timing', impl)
            result, catalogs = plan_baseline(snapshot, SearchBudget(max_checks=40_000_000,
                                                        max_reservations=8_000_000))
            plan = encode(result.plan) if result.plan is not None else None
            metrics = encode(result.metrics) if result.metrics is not None else None
            checked = validate(snapshot, result.plan).status.value if result.plan is not None else None
            outcomes.append((result.status.value, plan, metrics, checked))
    finally:
        monkeypatch.setattr(d0, 'timing', orig)
    assert outcomes[0] == outcomes[1]
    return outcomes[0]


@pytest.mark.parametrize('now',[1,2])
def test_moving_prefix(line, legacy, monkeypatch, now):
    prefix = LockedPrefix('1', BoundaryState(0,'A',D(0),P.IDLE),
                          (O('locked-ab', K.MOVE, 0, 2, edge_id='AB'),))
    r = (replace(line.robots[0], vertex=None, edge_id='AB', edge_distance=D('.5'), speed=D(1), mode=M.MOVING)
         if now==1 else replace(line.robots[0],vertex='B'))
    outcome=compare(replace(line,now=now,robots=(r,),locked_prefixes=(prefix,)), legacy, monkeypatch)
    assert outcome[0]=='VALID' and outcome[3]=='VALID'


@pytest.mark.parametrize('with_prefix',[False,True])
def test_partial_service_prefix(example, legacy, monkeypatch, with_prefix):
    s,p=example
    r=s.robots[1]; rp=p.robots[1]
    prefix=LockedPrefix('2',BoundaryState(0,'A2',r.orientation,P.PICKUP,'q2'),rp.operations[:1])
    r=replace(r,service_kind='pickup',service_remaining_ticks=5,mode=M.SERVICE)
    s=replace(s,now=5,robots=(r,),assignments=(s.assignments[1],),
              locked_prefixes=(prefix,) if with_prefix else ())
    outcome=compare(s,legacy,monkeypatch)
    assert outcome[0]=='VALID' and outcome[3]=='VALID'


def test_delivery_completed_prefix(example, legacy, monkeypatch):
    s,p=example
    r=s.robots[1]; rp=p.robots[1]
    prefix=LockedPrefix('2',BoundaryState(0,'A2',r.orientation,P.PICKUP,'q2'),rp.operations[:3])
    r=replace(r,vertex=None,edge_id='A2B2',edge_distance=D('.5'),speed=D(1),
              mode=M.MOVING,phase=P.LOADED,load=s.tasks[1].mass)
    s=replace(s,now=20,robots=(r,),assignments=(s.assignments[1],),locked_prefixes=(prefix,))
    outcome=compare(s,legacy,monkeypatch)
    assert outcome[0]=='VALID' and outcome[3]=='VALID'


def test_invalid_prefix_is_equivalent(line, legacy, monkeypatch):
    prefix=LockedPrefix('1',BoundaryState(0,'A',D(0),P.IDLE),
                        (O('locked-ab',K.MOVE,0,3,edge_id='AB'),))
    r=replace(line.robots[0],vertex=None,edge_id='AB',edge_distance=D('.5'),speed=D(1),mode=M.MOVING)
    outcome=compare(replace(line,now=1,robots=(r,),locked_prefixes=(prefix,)),legacy,monkeypatch)
    assert outcome[0]=='INVALID_INPUT'

@pytest.mark.parametrize('now',[1,2])
def test_locked_prefix_inside_critical_zone(transit, legacy, monkeypatch, now):
    prefix=LockedPrefix('1',BoundaryState(0,'A',D(0),P.IDLE),
                        (O('locked-ab',K.MOVE,0,2,edge_id='AB'),))
    r=(replace(transit.robots[0],vertex=None,edge_id='AB',edge_distance=D('.5'),speed=D(1),mode=M.MOVING)
       if now==1 else replace(transit.robots[0],vertex='B'))
    result=compare(replace(transit,now=now,robots=(r,),locked_prefixes=(prefix,)),legacy,monkeypatch)
    assert result[0] in ('VALID','INVALID_INPUT','INFEASIBLE','HORIZON')


def test_locked_prefix_after_turn(example, legacy, monkeypatch):
    from mhbo_warehouse.motion.kinematics import turn_profile
    from conftest import scenario
    s=scenario(example,{'A':(0,0),'B':(1,0),'C':(1,1)},
               (('A','B'),('B','C')),('A',),('C',))
    heading=s.graph.heading(s.graph.edge('BC'))
    spec=s.specifications[0]
    ticks=turn_profile(heading,spec.angular_speed,spec.angular_acceleration,s.timebase).ticks
    ops=(O('ab',K.MOVE,0,2,edge_id='AB'),
         O('turn',K.TURN,2,2+ticks,vertex='B',target_orientation=heading))
    prefix=LockedPrefix('1',BoundaryState(0,'A',D(0),P.IDLE),ops)
    r=replace(s.robots[0],vertex='B',orientation=heading)
    result=compare(replace(s,now=2+ticks,robots=(r,),locked_prefixes=(prefix,)),legacy,monkeypatch)
    assert result[0]=='VALID' and result[3]=='VALID'

@pytest.mark.parametrize('window', [(3,5),(5,9),(9,11)])
def test_locked_prefix_with_future_external_block(line, legacy, monkeypatch, window):
    from mhbo_warehouse.resources.reservations import ResourceReservation as R
    from mhbo_warehouse.resources.intervals import TimeInterval as I
    prefix=LockedPrefix('1',BoundaryState(0,'A',D(0),P.IDLE),
                        (O('locked-ab',K.MOVE,0,2,edge_id='AB'),))
    r=replace(line.robots[0],vertex='B')
    external=(R('BC','external:obstacle','hold','edge:BC',I(*window)),)
    result=compare(replace(line,now=2,robots=(r,),locked_prefixes=(prefix,),
                           external_reservations=external),legacy,monkeypatch)
    assert result[0] in ('VALID','INFEASIBLE','HORIZON')

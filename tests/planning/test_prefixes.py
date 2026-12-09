from dataclasses import replace
from decimal import Decimal as D
import pytest
from mhbo_warehouse.domain.plans import ResourceOperation as O, OperationKind as K
from mhbo_warehouse.domain.robots import BoundaryState, TaskPhase as P, RobotMode as M
from mhbo_warehouse.domain.snapshots import LockedPrefix
from mhbo_warehouse.resources.reservations import ResourceReservation as R
from mhbo_warehouse.resources.intervals import TimeInterval as I
from mhbo_warehouse.planning.budgets import SearchBudget
from mhbo_warehouse.planning.baseline import plan_baseline
from mhbo_warehouse.planning.results import Status as S
from mhbo_warehouse.validation.validator import validate, validate_prefixes


@pytest.mark.parametrize("now", [1, 2])
def test_moving_and_exact_prefix_boundary(line, now):
    prefix = LockedPrefix(
        "1",
        BoundaryState(0, "A", D(0), P.IDLE),
        (O("locked-ab", K.MOVE, 0, 2, edge_id="AB"),),
    )
    r = (
        replace(
            line.robots[0],
            vertex=None,
            edge_id="AB",
            edge_distance=D(".5"),
            speed=D(1),
            mode=M.MOVING,
        )
        if now == 1
        else replace(line.robots[0], vertex="B")
    )
    s = replace(line, now=now, robots=(r,), locked_prefixes=(prefix,))
    result, c = plan_baseline(s, SearchBudget())
    assert result.status == S.VALID, result
    assert result.plan.robots[0].operations[0] == prefix.operations[0]
    assert c.for_robot("1")[0].edges == ("BC",)
    assert result.metrics.parking_ticks == (("1", 4),)


@pytest.mark.parametrize("bad", ["duration", "actual", "external"])
def test_invalid_permanent_prefix_not_repaired(line, bad):
    prefix = LockedPrefix(
        "1",
        BoundaryState(0, "A", D(0), P.IDLE),
        (O("locked-ab", K.MOVE, 0, 2, edge_id="AB"),),
    )
    s = replace(
        line,
        now=1,
        robots=(
            replace(
                line.robots[0],
                vertex=None,
                edge_id="AB",
                edge_distance=D(".5"),
                speed=D(1),
                mode=M.MOVING,
            ),
        ),
        locked_prefixes=(prefix,),
    )
    if bad == "duration":
        s = replace(
            s,
            locked_prefixes=(
                replace(prefix, operations=(replace(prefix.operations[0], end=3),)),
            ),
        )
    if bad == "actual":
        s = replace(s, robots=(replace(s.robots[0], edge_distance=D(".9")),))
    if bad == "external":
        s = replace(
            s,
            external_reservations=(R("AB", "external", "permit", "edge:AB", I(0, 2)),),
        )
    b = SearchBudget()
    r, c = plan_baseline(s, b)
    assert (
        r.status == S.INVALID_INPUT
        and r.plan is None
        and b.counts.get("repairs", 0) == 0
    )


@pytest.mark.parametrize("with_prefix", [False, True])
def test_partial_service(example, with_prefix):
    s, p = example
    r = s.robots[1]
    rp = p.robots[1]
    prefix = LockedPrefix(
        "2", BoundaryState(0, "A2", r.orientation, P.PICKUP, "q2"), rp.operations[:1]
    )
    r = replace(r, service_kind="pickup", service_remaining_ticks=5, mode=M.SERVICE)
    s = replace(
        s,
        now=5,
        robots=(r,),
        assignments=(s.assignments[1],),
        locked_prefixes=(prefix,) if with_prefix else (),
    )
    result, c = plan_baseline(s, SearchBudget())
    assert result.status == S.VALID, result
    assert result.metrics.mean_flow_seconds == 7
    assert result.plan.robots[0].operations[0].start == (0 if with_prefix else 5)
    assert result.plan.robots[0].operations[0].end == 10


def test_delivery_completed_in_locked_prefix(example):
    s, p = example
    r = s.robots[1]
    rp = p.robots[1]
    prefix = LockedPrefix(
        "2", BoundaryState(0, "A2", r.orientation, P.PICKUP, "q2"), rp.operations[:3]
    )
    r = replace(
        r,
        vertex=None,
        edge_id="A2B2",
        edge_distance=D(".5"),
        speed=D(1),
        mode=M.MOVING,
        phase=P.LOADED,
        load=s.tasks[1].mass,
    )
    s = replace(
        s,
        now=20,
        robots=(r,),
        assignments=(s.assignments[1],),
        locked_prefixes=(prefix,),
    )
    result, c = plan_baseline(s, SearchBudget())
    assert result.status == S.VALID, result
    assert c.for_robot("2")[0].edges == ("B2P2",)
    assert result.metrics.mean_flow_seconds == 7
    assert result.plan.robots[0].operations[:3] == prefix.operations


def test_changed_confirmed_operation_rejected(line):
    prefix = LockedPrefix(
        "1",
        BoundaryState(0, "A", D(0), P.IDLE),
        (O("locked-ab", K.MOVE, 0, 2, edge_id="AB"),),
    )
    s = replace(
        line,
        now=2,
        robots=(replace(line.robots[0], vertex="B"),),
        locked_prefixes=(prefix,),
    )
    result, c = plan_baseline(s, SearchBudget())
    rp = result.plan.robots[0]
    altered = replace(
        result.plan,
        robots=(
            replace(
                rp,
                operations=(replace(rp.operations[0], id="changed"),)
                + rp.operations[1:],
            ),
        ),
    )
    assert validate(s, altered).status.value == "VALIDATION_FAILED"
    assert validate_prefixes(s, SearchBudget()).status == "PREFIX_CHECKED"


def test_long_service_and_loaded_return(example):
    s, _ = example
    r = s.robots[1]
    s = replace(
        s,
        robots=(r,),
        assignments=(s.assignments[1],),
        tasks=(replace(s.tasks[1], delivery_seconds=D(4)),),
        horizon=150,
    )
    result, _ = plan_baseline(s, SearchBudget())
    assert result.status == S.VALID
    assert result.metrics.mean_flow_seconds == 10 and result.metrics.parking_ticks == (
        ("2", 130),
    )
    returned = replace(
        s, now=100, robots=(replace(r, vertex="B2", phase=P.DELIVERED),), assignments=()
    )
    result, _ = plan_baseline(returned, SearchBudget())
    assert result.status == S.VALID and result.metrics.mean_flow_seconds is None
    assert not any(
        o.kind in (K.PICKUP, K.DELIVERY) for o in result.plan.robots[0].operations
    )


def test_prefix_ends_after_turn(example):
    from conftest import scenario
    from mhbo_warehouse.motion.kinematics import turn_profile

    s = scenario(
        example,
        {"A": (0, 0), "B": (1, 0), "C": (1, 1)},
        (("A", "B"), ("B", "C")),
        ("A",),
        ("C",),
    )
    heading = s.graph.heading(s.graph.edge("BC"))
    spec = s.specifications[0]
    ticks = turn_profile(
        heading, spec.angular_speed, spec.angular_acceleration, s.timebase
    ).ticks
    ops = (
        O("ab", K.MOVE, 0, 2, edge_id="AB"),
        O("turn", K.TURN, 2, 2 + ticks, vertex="B", target_orientation=heading),
    )
    prefix = LockedPrefix("1", BoundaryState(0, "A", D(0), P.IDLE), ops)
    r = replace(s.robots[0], vertex="B", orientation=heading)
    s = replace(s, now=2 + ticks, robots=(r,), locked_prefixes=(prefix,))
    result, _ = plan_baseline(s, SearchBudget())
    assert result.status == S.VALID, result
    assert result.plan.robots[0].operations[:2] == ops
    assert len([o for o in result.plan.robots[0].operations if o.kind == K.TURN]) == 1

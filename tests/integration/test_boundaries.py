from dataclasses import replace
from decimal import Decimal as D
from mhbo_warehouse.domain.graph import Vertex, Edge, WarehouseGraph
from mhbo_warehouse.domain.robots import TaskPhase as P, RobotMode as M, BoundaryState
from mhbo_warehouse.domain.plans import (
    ResourceOperation as O,
    OperationKind as K,
    RobotTemporalPlan,
)
from mhbo_warehouse.domain.snapshots import LockedPrefix
from mhbo_warehouse.resources.model import Resource, ResourceBinding as B, CriticalZone
from mhbo_warehouse.motion.kinematics import turn_profile
from mhbo_warehouse.resources.reservations import ResourceReservation as R
from mhbo_warehouse.resources.intervals import TimeInterval as I
from mhbo_warehouse.validation.validator import validate
from mhbo_warehouse.validation.results import ValidationStatus as S


def corner(example, interior=False):
    s, p = example
    g = WarehouseGraph(
        (
            Vertex("A", D(0), D(0), D(".4")),
            Vertex("B", D(1), D(0), D(".4")),
            Vertex("P", D(1), D(1), D(".4")),
        ),
        (
            Edge("AB", "A", "B", D(1), D(1), D(1)),
            Edge("BP", "B", "P", D(1), D(1), D(1)),
        ),
    )
    rm = replace(
        s.resource_map,
        resources=tuple(Resource(x, 1, 2) for x in ("A", "B", "P", "AB", "BP", "Z")),
        vertex_bindings=tuple(B(x, (x,)) for x in ("A", "B", "P")),
        edge_bindings=(B("AB", ("AB", "Z")), B("BP", ("BP", "Z"))),
        holding=("A", "P") if interior else ("A", "B", "P"),
        zones=(
            CriticalZone(
                "Z", ("AB", "BP"), ("B",) if interior else (), ("A",), ("P",), "Z"
            ),
        ),
    )
    r = replace(
        s.robots[0],
        vertex="A",
        parking="P",
        orientation=D(0),
        phase=P.IDLE,
        task_id=None,
    )
    s = replace(s, graph=g, resource_map=rm, robots=(r,), tasks=(), assignments=())
    heading = g.heading(g.edge("BP"))
    t = turn_profile(
        heading,
        s.specifications[0].angular_speed,
        s.specifications[0].angular_acceleration,
        s.timebase,
    ).ticks
    ops = (
        O("ab", K.MOVE, 0, 20, edge_id="AB"),
        O("turn", K.TURN, 20, 20 + t, vertex="B", target_orientation=heading),
        O("bp", K.MOVE, 20 + t, 40 + t, edge_id="BP"),
        O("park", K.PARK, 40 + t, None, vertex="P"),
    )
    p = replace(p, robots=(RobotTemporalPlan("1", ops),), genotype=None)
    return s, p


def replace_ops(p, ops):
    return replace(p, robots=(replace(p.robots[0], operations=tuple(ops)),))


def test_correct_corner_and_narrow_zone(example):
    s, p = corner(example, True)
    r = validate(s, p)
    assert r.status == S.VALID, r
    assert r.metrics.parking_ticks == (("1", 60),)
    assert r.metrics.remaining_distance_m == 2


def test_missing_turn(example):
    s, p = corner(example)
    ops = p.robots[0].operations
    p = replace_ops(
        p, (ops[0], replace(ops[2], start=20, end=40), replace(ops[3], start=40))
    )
    r = validate(s, p)
    assert r.status == S.FAILED and r.issues[0].code == "TURN_REQUIRED"


def test_short_turn(example):
    s, p = corner(example)
    ops = p.robots[0].operations
    p = replace_ops(p, (ops[0], replace(ops[1], end=39), *ops[2:]))
    assert validate(s, p).issues[0].code == "TURN_DURATION"


def test_wait_inside_critical_zone(example):
    s, p = corner(example, True)
    ops = p.robots[0].operations
    p = replace_ops(
        p,
        (
            ops[0],
            ops[1],
            O("wait", K.WAIT, 40, 41, vertex="B"),
            replace(ops[2], start=41, end=61),
            replace(ops[3], start=61),
        ),
    )
    assert validate(s, p).issues[0].code == "WAIT_FORBIDDEN"


def test_blocked_whole_traversal_buffer(example):
    s, p = corner(example, True)
    s = replace(
        s,
        external_reservations=(
            R("P", "external:obstacle", "blocked", "external", I(45, 65), 2),
        ),
    )
    r = validate(s, p)
    assert r.status == S.FAILED and any(i.resource_id == "P" for i in r.issues)


def test_locked_turn_cross_checks_angular_state(example):
    s, p = corner(example)
    # t=3s, midpoint of the turn: half angle, maximal angular velocity.
    ops = p.robots[0].operations
    profile = turn_profile(
        ops[1].target_orientation,
        s.specifications[0].angular_speed,
        s.specifications[0].angular_acceleration,
        s.timebase,
    )
    angle, speed, _ = profile.sample(D(1))
    r = replace(
        s.robots[0], vertex="B", orientation=angle, angular_speed=speed, mode=M.TURNING
    )
    prefix = LockedPrefix("1", BoundaryState(0, "A", D(0), P.IDLE), ops[:2])
    s = replace(s, now=30, robots=(r,), locked_prefixes=(prefix,))
    result = validate(s, p)
    assert result.status == S.VALID, result
    bad = replace(s, robots=(replace(r, angular_speed=D(0)),))
    assert validate(bad, p).status == S.INVALID_INPUT


def test_locked_prefix_end_boundary(example):
    s, p = corner(example)
    ops = p.robots[0].operations
    r = replace(s.robots[0], vertex="B", orientation=D(0))
    prefix = LockedPrefix("1", BoundaryState(0, "A", D(0), P.IDLE), ops[:1])
    s = replace(s, now=20, robots=(r,), locked_prefixes=(prefix,))
    result = validate(s, p)
    assert result.status == S.VALID, result


def test_remaining_service_without_moving_prefix(example):
    s, p = example
    r = s.robots[1]
    rp = p.robots[1]
    r = replace(r, service_kind="pickup", service_remaining_ticks=5, mode=M.SERVICE)
    s = replace(s, now=5, robots=(r,), assignments=(s.assignments[1],))
    ops = (replace(rp.operations[0], start=5),) + rp.operations[1:]
    p = replace(p, robots=(replace(rp, operations=ops),), genotype=None)
    result = validate(s, p)
    assert result.status == S.VALID, result
    assert result.metrics.mean_flow_seconds == 7


def test_locked_service_midpoint(example):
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
        locked_prefixes=(prefix,),
    )
    p = replace(p, robots=(rp,), genotype=None)
    result = validate(s, p)
    assert result.status == S.VALID, result


def test_prefix_before_release_rejected(example):
    s, p = example
    r = s.robots[1]
    rp = p.robots[1]
    prefix = LockedPrefix(
        "2", BoundaryState(0, "A2", r.orientation, P.PICKUP, "q2"), rp.operations[:1]
    )
    r = replace(r, service_kind="pickup", service_remaining_ticks=5, mode=M.SERVICE)
    q = replace(s.tasks[1], release_tick=3)
    s = replace(
        s,
        now=5,
        robots=(r,),
        tasks=(q,),
        assignments=(s.assignments[1],),
        locked_prefixes=(prefix,),
    )
    p = replace(p, robots=(rp,), genotype=None)
    result = validate(s, p)
    assert result.status in (S.FAILED, S.INVALID_INPUT) and result.metrics is None


def test_service_same_node_order_and_zero_duration(example):
    s, p = example
    r = s.robots[1]
    q = replace(s.tasks[1], delivery="A2", pickup_seconds=D(0), delivery_seconds=D(0))
    s = replace(s, robots=(r,), tasks=(q,), assignments=(s.assignments[1],))
    ops = (
        O("pickup", K.PICKUP, 0, 0, vertex="A2", task_id="q2"),
        O("delivery", K.DELIVERY, 0, 0, vertex="A2", task_id="q2"),
        O("move", K.MOVE, 0, 50, edge_id="A2B2"),
        O("return", K.MOVE, 50, 80, edge_id="B2P2"),
        O("park", K.PARK, 80, None, vertex="P2"),
    )
    p = replace(p, robots=(RobotTemporalPlan("2", ops),), genotype=None)
    result = validate(s, p)
    assert result.status == S.VALID, result
    assert result.metrics.mean_flow_seconds == 0
    assert not any(
        x.operation_id in ("pickup", "delivery")
        for x in result.reservations.reservations
    )


def test_turn_clearance(example):
    s, p = corner(example)
    g = replace(
        s.graph,
        vertices=tuple(
            replace(v, free_radius=D(".2")) if v.id == "B" else v
            for v in s.graph.vertices
        ),
    )
    r = validate(replace(s, graph=g), p)
    assert r.status == S.FAILED and r.issues[0].code == "VERTEX_CLEARANCE"


def test_external_guard_not_silently_added_twice(example):
    s, p = example
    # Z reservation ends at tick 8 after protection; robot 2 starts at protected tick 8.
    s = replace(
        s,
        external_reservations=(
            R("Z", "external:previous", "previous", "external", I(-100, 6), 2),
        ),
    )
    assert validate(s, p).status == S.VALID

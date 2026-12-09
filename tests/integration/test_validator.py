from dataclasses import replace, FrozenInstanceError
from decimal import Decimal as D
from fractions import Fraction
import pytest
from mhbo_warehouse.validation.validator import validate
from mhbo_warehouse.validation.results import ValidationStatus as S, ValidationBudget
from mhbo_warehouse.domain.plans import (
    OperationKind as K,
    ResourceOperation as O,
    RobotTemporalPlan,
)
from mhbo_warehouse.domain.robots import TaskPhase as P, RobotMode, BoundaryState
from mhbo_warehouse.domain.snapshots import LockedPrefix
from mhbo_warehouse.resources.reservations import ResourceReservation as R
from mhbo_warehouse.resources.intervals import TimeInterval as I, union
from mhbo_warehouse.errors import ModelError
from mhbo_warehouse.io.schemas import encode


def edit_robot(plan, id, func):
    return replace(
        plan,
        robots=tuple(
            replace(r, operations=tuple(func(r.operations))) if r.robot_id == id else r
            for r in plan.robots
        ),
    )


def assert_code(s, p, code, status=S.FAILED):
    result = validate(s, p)
    assert result.status == status, result
    assert code in [x.code for x in result.issues], result
    assert result.metrics is None
    return result


def test_three_robots_exact_measurements(example):
    s, p = example
    r = validate(s, p)
    assert r.status == S.VALID, r
    assert p.genotype.kappa == (1, 2, 1) and p.genotype.pi == ("2", "1", "3")
    assert r.metrics.mean_flow_seconds == Fraction(62, 5)
    assert r.metrics.remaining_distance_m == D(18)
    assert dict(r.metrics.parking_ticks) == {"2": 100, "1": 154, "3": 208}
    z = {x.owner: x.protected for x in r.reservations.for_resource("Z")}
    assert z == {"robot:2": I(8, 62), "robot:1": I(62, 116), "robot:3": I(116, 170)}
    assert s.timebase.seconds(s.horizon) == 25
    assert union(tuple(x.nominal for x in r.reservations.for_resource("v:B2"))) == (
        I(10, 100),
    )
    assert union(tuple(x.nominal for x in r.reservations.for_resource("v:P2"))) == (
        I(70, None),
    )


def test_collision(example, conflict_plan):
    r = assert_code(example[0], conflict_plan, "CAPACITY")
    assert any(x.resource_id == "Z" and x.start == 8 and x.end == 62 for x in r.issues)


def test_forbidden_direction(example):
    s, p = example
    bad = edit_robot(
        p,
        "2",
        lambda ops: [
            replace(o, edge_id="B2P2") if o.id == "2:cross" else o for o in ops
        ],
    )
    assert_code(s, bad, "ROUTE_EDGE")


def test_wrong_speed_duration(example):
    s, p = example
    bad = edit_robot(
        p,
        "2",
        lambda ops: [replace(o, end=59) if o.id == "2:cross" else o for o in ops],
    )
    assert_code(s, bad, "MOVE_DURATION")


def test_payload_input(example):
    s, p = example
    q = replace(s.tasks[0], mass=D(21))
    assert_code(
        replace(s, tasks=(q,) + s.tasks[1:]), p, "INVALID_INPUT", S.INVALID_INPUT
    )


def test_robot_does_not_fit(example):
    s, p = example
    graph = replace(
        s.graph,
        edges=tuple(
            replace(e, width=D(".49")) if e.id == "A2B2" else e for e in s.graph.edges
        ),
    )
    assert_code(replace(s, graph=graph), p, "EDGE_CLEARANCE")


def test_wrong_service_duration(example):
    s, p = example
    bad = edit_robot(
        p,
        "1",
        lambda ops: [replace(o, end=9) if o.kind == K.PICKUP else o for o in ops],
    )
    assert_code(s, bad, "SERVICE_DURATION")


def test_delivery_before_pickup(example):
    s, p = example
    bad = edit_robot(
        p,
        "1",
        lambda ops: [
            replace(o, kind=K.DELIVERY) if o.kind == K.PICKUP else o for o in ops
        ],
    )
    assert_code(s, bad, "TASK_ORDER")


def test_double_pickup(example):
    s, p = example
    bad = edit_robot(
        p,
        "2",
        lambda ops: [
            ops[0],
            replace(ops[0], id="duplicate", start=10, end=20),
            *ops[1:],
        ],
    )
    assert_code(s, bad, "TASK_ORDER")


def test_future_task_is_input_error(example):
    s, p = example
    s = replace(s, tasks=(replace(s.tasks[0], release_tick=1),) + s.tasks[1:])
    assert_code(s, p, "INVALID_INPUT", S.INVALID_INPUT)


def test_temporal_gap(example):
    s, p = example
    bad = edit_robot(p, "1", lambda ops: [o for o in ops if o.kind != K.WAIT])
    assert_code(s, bad, "TEMPORAL_GAP")


def test_delivery_does_not_remove_robot(example):
    s, p = example
    bad = edit_robot(p, "2", lambda ops: ops[:-2])
    assert_code(s, bad, "FINAL_PARKING")


def test_finite_parking_rejected(example):
    s, p = example
    bad = edit_robot(
        p,
        "2",
        lambda ops: [replace(o, end=250) if o.kind == K.PARK else o for o in ops],
    )
    assert_code(s, bad, "FINAL_PARKING")


def test_blocked_exit_buffer(example):
    s, p = example
    obstacle = R("v:B2", "external:blocked", "obstacle", "external", I(60, None), 2)
    assert_code(replace(s, external_reservations=(obstacle,)), p, "CAPACITY")


def test_wrong_exit_buffer(example):
    s, p = example
    rm = s.resource_map
    zone = replace(rm.zones[0], exit_buffers=("B1", "B3"))
    assert_code(
        replace(s, resource_map=replace(rm, zones=(zone,))), p, "ZONE_EXIT_BUFFER"
    )


def test_wait_at_forbidden_location(example):
    s, p = example
    rm = replace(
        s.resource_map,
        holding=tuple(v for v in s.resource_map.holding if v != "A1"),
        zones=tuple(
            replace(z, upstream_holding=("A2", "A3")) for z in s.resource_map.zones
        ),
    )
    assert_code(replace(s, resource_map=rm), p, "WAIT_FORBIDDEN")


def test_parking_stays_occupied_beyond_horizon(example):
    s, p = example
    obstacle = R("v:P2", "external:later", "later", "external", I(1000, 1100), 2)
    assert_code(replace(s, external_reservations=(obstacle,)), p, "CAPACITY")


def test_horizon_counts_return(example):
    s, p = example
    assert_code(replace(s, horizon=200), p, "HORIZON")


def test_horizon_equal_arrival_is_allowed(example):
    s, p = example
    assert validate(replace(s, horizon=208), p).status == S.VALID


@pytest.mark.parametrize(
    "field,value", [("horizon", 0), ("known_until", 250), ("known_from", 0)]
)
def test_bad_time_window(example, field, value):
    s, p = example
    assert_code(replace(s, **{field: value}), p, "INVALID_INPUT", S.INVALID_INPUT)


def test_bad_map_resource(example):
    s, p = example
    rm = replace(
        s.resource_map,
        resources=tuple(r for r in s.resource_map.resources if r.id != "Z"),
    )
    assert_code(replace(s, resource_map=rm), p, "INVALID_INPUT", S.INVALID_INPUT)


def test_bad_map_geometry(example):
    s, p = example
    g = replace(
        s.graph, edges=(replace(s.graph.edges[0], length=D(3)),) + s.graph.edges[1:]
    )
    assert_code(replace(s, graph=g), p, "INVALID_INPUT", S.INVALID_INPUT)


def test_negative_duration(example):
    s, p = example
    bad = edit_robot(p, "1", lambda ops: [replace(ops[0], end=-1), *ops[1:]])
    assert_code(s, bad, "INVALID_INPUT", S.INVALID_INPUT)


def test_noninteger_tick(example):
    s, p = example
    bad = edit_robot(p, "1", lambda ops: [replace(ops[0], start=0.0), *ops[1:]])
    assert_code(s, bad, "INVALID_INPUT", S.INVALID_INPUT)


@pytest.mark.parametrize(
    "budget",
    [
        ValidationBudget(0),
        ValidationBudget(500),
        ValidationBudget(max_reservations=1),
        ValidationBudget(deadline=0),
    ],
)
def test_limits_not_infeasibility(example, budget):
    result = validate(*example, budget=replace(budget))
    assert result.status == S.LIMIT and result.metrics is None


def test_no_snapshot_mutation_and_repeatability(example):
    s, p = example
    before = encode(s)
    before_plan = encode(p)
    first = validate(s, p)
    second = validate(s, p)
    assert first == second
    assert encode(s) == before and encode(p) == before_plan
    with pytest.raises(FrozenInstanceError):
        s.horizon = 300
    with pytest.raises(FrozenInstanceError):
        s.graph.vertices[0].x = D(0)
    with pytest.raises(ModelError):
        replace(s, robots=list(s.robots))


def test_missing_robot(example):
    s, p = example
    assert_code(s, replace(p, robots=p.robots[:-1]), "FLEET_COVERAGE")


def test_other_context(example):
    s, p = example
    assert_code(s, replace(p, context_version=2), "CONTEXT_MISMATCH")


def test_return_only_has_no_fake_flow_time(example):
    s, p = example
    robot = replace(s.robots[1], vertex="B2", phase=P.DELIVERED, load=D(0))
    s = replace(s, robots=(robot,), assignments=())
    ops = (
        O("return", K.MOVE, 0, 30, edge_id="B2P2"),
        O("park", K.PARK, 30, None, vertex="P2"),
    )
    p = replace(p, robots=(RobotTemporalPlan("2", ops),), genotype=None)
    r = validate(s, p)
    assert r.status == S.VALID, r
    assert r.metrics.mean_flow_seconds is None and r.metrics.remaining_distance_m == 2


def test_empty_active_idle_still_reserves_space(example):
    s, p = example
    robot = replace(s.robots[1], vertex="P2", phase=P.IDLE, task_id=None)
    s = replace(s, robots=(robot,), assignments=(), tasks=())
    p = replace(
        p,
        robots=(RobotTemporalPlan("2", (O("park", K.PARK, 0, None, vertex="P2"),)),),
        genotype=None,
    )
    result = validate(s, p)
    assert result.status == S.VALID and result.metrics.mean_flow_seconds is None
    assert result.reservations.reservations[0].protected == I(-2, None)


def make_locked(example):
    s, p = example
    robot = s.robots[1]
    rp = p.robots[1]
    anchor = BoundaryState(0, "A2", robot.orientation, P.PICKUP, "q2")
    locked = LockedPrefix("2", anchor, rp.operations[:2])
    # t=2s: one second into a 4m move, displacement .5m, speed 1m/s.
    robot = replace(
        robot,
        vertex=None,
        edge_id="A2B2",
        edge_distance=D(".5"),
        speed=D(1),
        load=D(10),
        phase=P.LOADED,
        mode=RobotMode.MOVING,
    )
    s = replace(
        s,
        now=20,
        robots=(robot,),
        assignments=(s.assignments[1],),
        locked_prefixes=(locked,),
    )
    p = replace(p, robots=(rp,), genotype=None)
    return s, p


def test_moving_locked_prefix_and_valid_continuation(example):
    s, p = make_locked(example)
    result = validate(s, p)
    assert result.status == S.VALID, result
    assert (
        result.metrics.remaining_distance_m == 2
    )  # locked 4m is common context, not suffix
    assert result.metrics.mean_flow_seconds == 7


def test_prefix_change_rejected(example):
    s, p = make_locked(example)
    bad = edit_robot(
        p,
        "2",
        lambda ops: [replace(o, id="changed") if o.kind == K.MOVE else o for o in ops],
    )
    assert_code(s, bad, "LOCKED_PREFIX_CHANGED")


def test_inconsistent_actual_prefix_state(example):
    s, p = make_locked(example)
    s = replace(s, robots=(replace(s.robots[0], edge_distance=D(".6")),))
    assert_code(s, p, "INVALID_INPUT", S.INVALID_INPUT)


def test_external_conflict_with_prefix(example):
    s, p = make_locked(example)
    s = replace(
        s,
        external_reservations=(
            R("Z", "external:block", "block", "external", I(10, 50), 2),
        ),
    )
    assert_code(s, p, "CAPACITY")


def test_geometry_independent_of_capacity(example, conflict_plan):
    s, p = example
    rm = s.resource_map
    rm = replace(
        rm,
        resources=tuple(
            replace(r, capacity=2) if r.id == "Z" else r for r in rm.resources
        ),
        incompatible=(
            ("edge:A1B1", "edge:A2B2"),
            ("edge:A1B1", "edge:A3B3"),
            ("edge:A2B2", "edge:A3B3"),
        ),
    )
    assert_code(replace(s, resource_map=rm), conflict_plan, "GEOMETRY_CONFLICT")

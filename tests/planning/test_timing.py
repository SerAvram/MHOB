from dataclasses import replace
from itertools import product
from random import Random
import pytest
from mhbo_warehouse.domain.plans import (
    ResourceOperation as O,
    OperationKind as K,
    RobotTemporalPlan,
    FleetTemporalPlan,
)
from mhbo_warehouse.resources.reservations import (
    ResourceReservation as R,
    ReservationTable,
)
from mhbo_warehouse.resources.intervals import TimeInterval as I
from mhbo_warehouse.resources.model import Resource, CriticalZone
from mhbo_warehouse.planning.budgets import SearchBudget
from mhbo_warehouse.planning.context import prepare_context
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.planning.timing import timing
from mhbo_warehouse.planning.results import Status as S
from mhbo_warehouse.planning.safe_intervals import Availability
from mhbo_warehouse.validation.validator import validate
from mhbo_warehouse.resources.conflicts import find_conflicts
from mhbo_warehouse.validation.results import ValidationBudget


def timed(s):
    b = SearchBudget(max_checks=5_000_000, max_reservations=1_000_000)
    c = prepare_context(s, b)
    route = generate_catalogs(s, b, context=c).catalogs.for_robot("1")[0]
    return timing(c, route, c.permanent, b), b


def departures(plan):
    return tuple(o.start for o in plan.operations if o.kind == K.MOVE)


def brute_force(s):
    """Independent tiny oracle: enumerate TWO departures, build operations directly,\n    then use the independent full replay (no planner, catalog or safe-interval helper)."""
    feasible = []
    for d1, d2 in product(range(s.horizon + 1), repeat=2):
        if d2 < d1 + 2 or d2 + 2 > s.horizon:
            continue
        ops = []
        if d1:
            ops.append(O("w0", K.WAIT, 0, d1, vertex="A"))
        ops.append(O("ab", K.MOVE, d1, d1 + 2, edge_id="AB"))
        if d2 > d1 + 2:
            ops.append(O("w1", K.WAIT, d1 + 2, d2, vertex="B"))
        ops.extend(
            (
                O("bc", K.MOVE, d2, d2 + 2, edge_id="BC"),
                O("park", K.PARK, d2 + 2, None, vertex="C"),
            )
        )
        p = FleetTemporalPlan(
            s.id, s.context_version, "oracle", (RobotTemporalPlan("1", tuple(ops)),)
        )
        if validate(s, p).status.value == "VALID":
            feasible.append((d2 + 2, (d1, d2)))
    return min(feasible) if feasible else None


@pytest.mark.parametrize("end", [2, 3, 4, 5, 6])
def test_later_arrival_nonholding_matches_oracle(transit, end):
    s = replace(
        transit,
        horizon=8,
        external_reservations=(R("BC", "external", "blocked", "edge:BC", I(0, end)),),
    )
    result, b = timed(s)
    oracle = brute_force(s)
    assert oracle is not None
    assert result.status == S.VALID
    assert (result.plan.operations[-1].start, departures(result.plan)) == oracle
    assert not any(o.kind == K.WAIT and o.vertex == "B" for o in result.plan.operations)
    if end > 2:
        assert departures(result.plan)[0] > 0


def test_holding_tie_break_wait_as_late_as_possible(line):
    s = replace(
        line,
        external_reservations=(R("BC", "external", "blocked", "edge:BC", I(0, 4)),),
    )
    r, _ = timed(s)
    assert departures(r.plan) == (0, 4)
    assert (r.plan.operations[-1].start, departures(r.plan)) == brute_force(s)


@pytest.mark.parametrize("resource", ["B", "AB", "BC"])
def test_resource_blocking(line, resource):
    maneuver = "node:B" if resource == "B" else "edge:" + resource
    s = replace(
        line,
        external_reservations=(R(resource, "external", "busy", maneuver, I(0, 3)),),
    )
    r, _ = timed(s)
    assert r.status == S.VALID
    fleet = FleetTemporalPlan(s.id, s.context_version, "check", (r.plan,))
    assert validate(s, fleet).status.value == "VALID"
    assert (r.plan.operations[-1].start, departures(r.plan)) == brute_force(s)


def test_no_wait_anywhere_cannot_delay(transit):
    # A must remain a legal initial holding; an occupied initial node makes any delay invalid.
    s = replace(
        transit,
        external_reservations=(
            R("A", "x", "closure", "node:A", I(2, None)),
            R("BC", "y", "closed", "edge:BC", I(0, 4)),
        ),
    )
    r, _ = timed(s)
    assert r.status == S.INFEASIBLE and r.plan is None
    assert brute_force(s) is None


@pytest.mark.parametrize("horizon,expected", [(4, S.VALID), (3, S.HORIZON)])
def test_return_horizon(line, horizon, expected):
    r, _ = timed(replace(line, horizon=horizon))
    assert r.status == expected


def test_indefinite_parking_conflict_after_horizon(line):
    s = replace(
        line,
        external_reservations=(R("C", "external", "future", "node:C", I(30, None)),),
    )
    r, _ = timed(s)
    assert r.status == S.INFEASIBLE


def test_buffer_not_available(transit):
    s = replace(
        transit,
        external_reservations=(R("C", "external", "buffer", "node:C", I(0, None)),),
    )
    r, _ = timed(s)
    assert r.status == S.INFEASIBLE and r.plan is None


def test_adjacent_zones_without_holding(transit):
    rm = transit.resource_map
    zones = (
        replace(rm.zones[0], edges=("AB",)),
        CriticalZone("zone2", ("BC",), ("B",), ("A",), ("C",), "Z2"),
    )
    bindings = tuple(
        replace(b, resources=(b.object_id, "Z" if b.object_id == "AB" else "Z2"))
        for b in rm.edge_bindings
    )
    s = replace(
        transit,
        resource_map=replace(
            rm,
            resources=rm.resources + (Resource("Z2", 1),),
            zones=zones,
            edge_bindings=bindings,
        ),
        external_reservations=(R("BC", "external", "delay", "edge:BC", I(0, 4)),),
    )
    r, _ = timed(s)
    assert r.status == S.VALID and departures(r.plan) == (2, 4)


def test_safe_intervals_half_open_capacity_guard_and_gamma(line):
    rm = line.resource_map
    rm = replace(
        rm,
        resources=tuple(
            replace(r, capacity=2) if r.id == "B" else r for r in rm.resources
        ),
        incompatible=(("edge:AB", "node:C"),),
    )
    table = ReservationTable(
        (
            R("B", "a", "1", "node:B", I(0, 3)),
            R("B", "a", "2", "node:B", I(1, 5)),
            R("B", "b", "3", "node:B", I(2, 4)),
            R("C", "c", "4", "node:C", I(6, 8)),
        )
    )
    a = Availability(table, rm, "robot:1", SearchBudget())
    assert a.intervals("B", "node:B", 0, 10) == (I(0, 2), I(4, 10))
    assert a.intervals("AB", "edge:AB", 0, 10) == (I(0, 6), I(8, 10))
    assert a.check((R("B", "robot:1", "touch", "node:B", I(4, 5)),)) is None
    assert a.check((R("B", "robot:1", "guard", "node:B", I(4, 5), 1),)) is not None


def test_availability_matches_independent_conflict_oracle(line):
    rng = Random(725)
    rm = replace(
        line.resource_map,
        resources=tuple(
            replace(r, capacity=2) if r.id == "B" else r
            for r in line.resource_map.resources
        ),
        incompatible=(("node:B", "edge:AB"),),
    )
    for _ in range(80):
        rs = tuple(
            R(
                "B",
                f"o{j}",
                f"r{j}",
                "node:B",
                I(rng.randrange(5), rng.randrange(5, 10)),
                rng.randrange(2),
            )
            for j in range(2)
        )
        if rng.randrange(2):
            rs += (R("AB", "x", "gamma", "edge:AB", I(4, 6)),)
        new = R(
            "B",
            "robot:1",
            "new",
            "node:B",
            I(rng.randrange(6), rng.randrange(6, 12)),
            rng.randrange(2),
        )
        a = Availability(ReservationTable(rs), rm, "robot:1", SearchBudget())
        actual = a.check((new,)) is not None
        expected = any(
            "robot:1" in i.robots
            for i in find_conflicts(
                ReservationTable(rs + (new,)), rm, ValidationBudget()
            )
        )
        assert actual == expected


def test_timing_respects_cross_resource_geometry(line):
    rm = replace(line.resource_map, incompatible=(("edge:AB", "node:C"),))
    s = replace(
        line,
        resource_map=rm,
        external_reservations=(R("C", "external", "crossing", "node:C", I(0, 3)),),
    )
    r, _ = timed(s)
    assert r.status == S.VALID and departures(r.plan) == (3, 5)


def test_timing_capacity_two_vs_one(transit):
    # Z is shared, while each edge still has an exclusive edge resource.
    s = replace(
        transit, external_reservations=(R("Z", "other", "zone-use", "node:C", I(0, 4)),)
    )
    one, _ = timed(s)
    two_s = replace(
        s,
        resource_map=replace(
            s.resource_map,
            resources=tuple(
                replace(r, capacity=2) if r.id == "Z" else r
                for r in s.resource_map.resources
            ),
        ),
    )
    two, _ = timed(two_s)
    assert one.status == two.status == S.VALID
    assert departures(one.plan) == (4, 6) and departures(two.plan) == (0, 2)

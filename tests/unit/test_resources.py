from decimal import Decimal as D
import pytest
from mhbo_warehouse.resources.intervals import TimeInterval as I, union
from mhbo_warehouse.resources.reservations import (
    ResourceReservation as R,
    ReservationTable,
)
from mhbo_warehouse.resources.model import WarehouseResourceMap, Resource
from mhbo_warehouse.resources.conflicts import find_conflicts
from mhbo_warehouse.validation.results import ValidationBudget
from mhbo_warehouse.errors import ModelError


def check(entries, capacity=1, incompatible=()):
    rm = WarehouseResourceMap(
        (Resource("r", capacity),),
        (),
        (),
        (),
        (),
        incompatible,
        D(".05"),
        "test map",
        "1",
    )
    return find_conflicts(ReservationTable(tuple(entries)), rm, ValidationBudget())


def r(owner, start, end, kind="a", guard=0, op="op"):
    return R("r", owner, op, kind, I(start, end), guard)


@pytest.mark.parametrize(
    "first,second,overlap",
    [
        (I(0, 2), I(2, 4), False),
        (I(0, 3), I(2, 4), True),
        (I(2, 2), I(0, 4), False),
        (I(2, None), I(100, 200), True),
        (I(-2, 0), I(0, None), False),
    ],
)
def test_half_open(first, second, overlap):
    assert first.overlaps(second) == overlap
    assert second.overlaps(first) == overlap


def test_interval_negative_duration():
    with pytest.raises(ModelError):
        I(2, 1)
    with pytest.raises(ModelError):
        I(0.0, 1)
    with pytest.raises(ModelError):
        I(True, 2)


def test_union_owners():
    assert union((I(0, 3), I(2, 4), I(4, None), I(30, 40))) == (I(0, None),)
    assert not check([r("a", 0, 10, op="1"), r("a", 5, 20, op="2")])
    assert check([r("a", 0, 10), r("b", 5, 20)])[0].code == "CAPACITY"


def test_guard_exactly_once_and_zero_operation():
    a = r("a", 10, 60, guard=2)
    b = r("b", 64, 114, guard=2)
    assert a.protected == I(8, 62)
    assert b.protected == I(62, 116)
    assert not check([a, b])
    assert I(10, 10).protected(2) == I(10, 10)
    assert check([a, r("b", 63, 113, guard=2)])


def test_capacity_two_and_distinct_owners():
    assert not check([r("a", 0, 10), r("a", 0, 10, op="2"), r("b", 0, 10)], 2)
    assert check([r("a", 0, 10), r("b", 0, 10), r("c", 0, 10)], 2)


def test_maneuver_conflict_despite_capacity():
    issues = check(
        [r("a", 0, 10, "left"), r("b", 0, 10, "right")], 2, (("left", "right"),)
    )
    assert [x.code for x in issues] == ["GEOMETRY_CONFLICT"]


@pytest.mark.parametrize(
    "kinds", [("forward", "reverse"), ("forward", "forward"), ("vertex", "vertex")]
)
def test_exclusive_edge_and_vertex_conflict(kinds):
    assert check([r("a", 0, 10, kinds[0]), r("b", 5, 15, kinds[1])])


def test_unknown_release_and_late_parking():
    assert check([r("a", 10, None), r("b", 10_000, 10_001)])
    assert not check([r("a", 0, 10), r("b", 10, None)])


def test_reservation_table_is_persistent():
    old = ReservationTable()
    new = old.add(r("a", 0, 10))
    assert not old.reservations and len(new.reservations) == 1


def test_capacity_matches_independent_discrete_oracle():
    """Seeded bounded property check: enumerate ticks instead of sweeping events."""
    from random import Random

    rng = Random(711)
    for _ in range(150):
        entries = []
        capacity = rng.randint(1, 3)
        for n in range(rng.randint(0, 12)):
            start = rng.randint(-5, 10)
            entries.append(
                r(
                    str(rng.randint(1, 4)),
                    start,
                    start + rng.randint(0, 8),
                    guard=rng.randint(0, 2),
                    op=str(n),
                )
            )
        expected = any(
            len(
                {
                    x.owner
                    for x in entries
                    if not x.nominal.empty
                    and x.nominal.start - x.guard_ticks
                    <= t
                    < x.nominal.end + x.guard_ticks
                }
            )
            > capacity
            for t in range(-8, 22)
        )
        assert bool(check(entries, capacity)) == expected

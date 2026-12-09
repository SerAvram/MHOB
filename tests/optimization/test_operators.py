from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction as F
from itertools import permutations
from random import Random
from types import SimpleNamespace
import pytest
from mhbo_warehouse.domain.plans import Genotype, FleetTemporalPlan
from mhbo_warehouse.optimization.population import (
    Individual,
    check_genotype,
    select_survivors,
    better,
)
from mhbo_warehouse.optimization.crossover import recombine, crossover
from mhbo_warehouse.optimization.mutation import mutate, insert
from mhbo_warehouse.optimization.mating_flight import mating_probability, mating_flight
from mhbo_warehouse.optimization.elite import EliteArchive, replace_queen
from mhbo_warehouse.errors import ModelError
from .conftest import config, budget


def catalog(ks):
    return SimpleNamespace(
        robots=tuple(
            SimpleNamespace(robot_id=str(i + 1), routes=tuple(range(k)))
            for i, k in enumerate(ks)
        )
    )


def ind(pi=("1", "2"), jt=12, kappa=None):
    ids = tuple(sorted(pi))
    x = Genotype(ids, kappa or (1,) * len(ids), tuple(pi))
    return Individual(
        x, "ctx", "cat", FleetTemporalPlan("s", 1, "test", (), x), F(jt), D(3), 1
    )


class ControlledRng:
    def __init__(self, us):
        self.us = iter(us)

    def uniform(self, lo, hi):
        return lo

    def randrange(self, n):
        return n - 1  # leave Fisher–Yates order unchanged

    def random(self):
        return next(self.us)


def test_mating_numbers_and_updates():
    assert mating_probability(1.2, 1.5, 0.5) == pytest.approx(0.548811636094)
    q = ind(jt=12)
    d = ind(("2", "1"), 15)
    flight = mating_flight(q, (d,), F(10), config(), ControlledRng([0.4]), budget())
    e = flight.encounters[0]
    assert e.accepted and e.next_speed == 0.45 and e.next_energy == 0.75
    assert mating_probability(1.2, 1.5, e.next_speed) == pytest.approx(0.513417119032)
    assert flight.queen is q and flight.sperm == (d,)


@pytest.mark.parametrize("u,accepted", [(0.4, True), (0.6, False)])
def test_accept_and_reject(u, accepted):
    f = mating_flight(
        ind(jt=12), (ind(("2", "1"), 15),), 10, config(), ControlledRng([u]), budget()
    )
    assert f.encounters[0].accepted == accepted
    assert f.encounters[0].next_energy == 0.75  # also after rejection


def test_equal_fitness_acceptance():
    f = mating_flight(
        ind(), (ind(("2", "1")),), 10, config(), ControlledRng([0.999]), budget()
    )
    assert f.encounters[0].probability == 1 and len(f.sperm) == 1


@pytest.mark.parametrize(
    "changes,expected",
    [
        ({"energy": 0.1, "energy_step": 0.1}, "ENERGY_EXHAUSTED"),
        ({"s_min": 0.46}, "SPEED_THRESHOLD"),
        ({"s_max": 1}, "SPERMATHECA_FULL"),
    ],
)
def test_flight_stops(changes, expected):
    people = [ind(p) for p in permutations(("1", "2", "3"))]
    f = mating_flight(
        people[0],
        people[1:],
        10,
        config(**changes),
        ControlledRng([0.1] * 10),
        budget(),
    )
    assert len(f.encounters) == 1 and f.stop_reason == expected


def test_decimal_energy_no_extra_attempt():
    people = [ind(p) for p in permutations(("1", "2", "3"))]
    f = mating_flight(
        people[0],
        people[1:],
        10,
        config(energy=0.3, energy_step=0.1, s_max=9),
        ControlledRng([0.1] * 10),
        budget(),
    )
    assert len(f.encounters) == 3 and f.encounters[-1].next_energy == 0


def test_drones_no_repeats_and_frozen_queen():
    people = [ind(p) for p in permutations(("1", "2", "3"))]
    q = people[0]
    f = mating_flight(
        q, people[1:], 10, config(s_max=10, energy=10), Random(4), budget()
    )
    assert len({e.drone for e in f.encounters}) == 5
    assert f.queen == q and q.genotype.pi == ("1", "2", "3")
    with pytest.raises(ModelError):
        mating_flight(q, (people[1], people[1]), 10, config(), Random(0), budget())


def test_crossover_five_robot_example():
    c = catalog((3, 2, 3, 2, 2))
    ids = tuple(str(i) for i in range(1, 6))
    q = Genotype(ids, (1, 2, 1, 2, 1), ids)
    d = Genotype(ids, (3, 1, 2, 1, 2), ("4", "1", "5", "2", "3"))
    y = recombine(q, d, c, (1, 0, 1, 0, 0), 1, 2)
    assert y.kappa == (1, 1, 1, 1, 2) and y.pi == ("4", "2", "3", "1", "5")


@pytest.mark.parametrize("n", [1, 2, 3, 5])
def test_structural_operator_cases(n):
    c = catalog((2,) * n)
    ids = tuple(str(i + 1) for i in range(n))
    q = Genotype(ids, (1,) * n, ids)
    d = replace(q, kappa=(2,) * n, pi=ids[::-1])
    assert recombine(q, d, c, (1,) * n, 0, n - 1) == q
    for seed in range(30):
        y, mask, frag = crossover(q, d, c, Random(seed))
        check_genotype(y, c)
        assert recombine(q, q, c, mask, *frag) == q
        m = mutate(y, c, Random(seed), 1)
        check_genotype(m.genotype, c)


def test_exhaustive_left_fill_oracle():
    c = catalog((2, 2, 2))
    ids = ("1", "2", "3")
    for p in permutations(ids):
        for d in permutations(ids):
            q = Genotype(ids, (1, 1, 1), p)
            drone = Genotype(ids, (2, 2, 2), d)
            for a in range(3):
                for b in range(a, 3):
                    fixed = {i: p[i] for i in range(a, b + 1)}
                    free = [i for i in range(3) if i not in fixed]
                    remaining = [x for x in d if x not in fixed.values()]
                    expected = dict(fixed)
                    expected.update(zip(free, remaining))
                    y = recombine(q, drone, c, (1, 0, 1), a, b)
                    assert y.pi == tuple(expected[i] for i in range(3))


def test_uniform_fragment_ranks():
    class R:
        def __init__(self, j):
            self.j = j

        def randrange(self, n):
            return 0 if n == 2 else self.j

    c = catalog((1,) * 3)
    x = Genotype(("1", "2", "3"), (1,) * 3, ("1", "2", "3"))
    assert {crossover(x, x, c, R(j))[2] for j in range(6)} == {
        (a, b) for a in range(3) for b in range(a, 3)
    }


def test_route_mutation_and_no_alternative():
    c = catalog((3,))
    x = Genotype(("1",), (1,), ("1",))
    seen = {mutate(x, c, Random(i), 1).genotype.kappa for i in range(50)}
    assert seen == {(2,), (3,)}
    assert not mutate(x, c, Random(1), 0).attempted
    z = mutate(x, catalog((1,)), Random(0), 0, force=True)
    assert z.operator == "NO_APPLICABLE_OPERATOR" and z.attempted and not z.changed


def test_swap_insert_and_family_selection():
    x = Genotype(("1", "2", "3"), (1,) * 3, ("1", "2", "3"))
    for ks, expected in [
        ((1, 1, 1), {"swap", "insert"}),
        ((2, 1, 1), {"swap", "insert", "route"}),
    ]:
        c = catalog(ks)
        results = [mutate(x, c, Random(i), 1) for i in range(100)]
        assert {r.operator for r in results} == expected
        assert all(r.changed for r in results)
    assert insert(x.pi, 0, 2) == ("2", "3", "1")
    assert insert(x.pi, 2, 0) == ("3", "1", "2")


def test_archive_strict_and_context_boundary():
    q = ind(("2", "1"))
    equal = ind()
    good = ind(jt=10)
    a = EliteArchive()
    assert a.offer(q)
    assert not a.offer(equal) and a.best is q
    assert replace_queen(q, equal) is q
    assert a.offer(good) and a.best is good and better(good, q)
    with pytest.raises(ModelError):
        a.offer(replace(good, catalog_id="foreign"))
    assert all(b.quality < a.quality for a, b in zip(a.history, a.history[1:]))


def test_survivor_quota_and_queen():
    people = [ind(p, jt=10 + i) for i, p in enumerate(permutations(("1", "2", "3")))]
    q = people[0]
    survivors = select_survivors(q, people + people, 4, Random(7))
    assert len(survivors) == 4 and survivors[0] is q
    assert people[1] in survivors and people[2] in survivors  # ceil(3/2)=2
    assert len({x.genotype for x in survivors}) == 4
    assert select_survivors(q, people, 1, Random(7)) == (q,)

from collections import Counter
from dataclasses import replace
from fractions import Fraction
from random import Random
from types import SimpleNamespace
import pytest
from mhbo_warehouse.domain.plans import Genotype
from mhbo_warehouse.errors import ModelError
from mhbo_warehouse.optimization.abc_operators import neighbor
from mhbo_warehouse.optimization.abc_colony import (
    FoodSource,
    rank_probabilities,
    choose_source,
    check_colony,
    replace_source,
)
from mhbo_warehouse.optimization.population import (
    Individual,
    deterministic_seeds,
    check_genotype,
)
from mhbo_warehouse.optimization.elite import EliteArchive
from mhbo_warehouse.planning.evaluation import evaluate
from .conftest import budget


def cats(n, ks=2):
    return SimpleNamespace(
        robots=tuple(
            SimpleNamespace(robot_id=str(i), routes=tuple(range(ks))) for i in range(n)
        )
    )


@pytest.mark.parametrize("n,k", [(1, 1), (1, 3), (2, 1), (3, 3), (5, 2)])
def test_neighbors_preserve_one_change(n, k):
    c = cats(n, k)
    x = Genotype(
        tuple(str(i) for i in range(n)), (1,) * n, tuple(str(i) for i in range(n))
    )
    rng = Random(5)
    unchanged = repr(c)
    for _ in range(150):
        result = neighbor(x, c, rng)
        if n == k == 1:
            assert result.genotype is None and result.operator == "NO_NEIGHBOR"
            continue
        y = result.genotype
        check_genotype(y, c)
        assert y != x
        if result.operator == "route":
            assert y.pi == x.pi and sum(a != b for a, b in zip(x.kappa, y.kappa)) == 1
        else:
            assert y.kappa == x.kappa and sorted(y.pi) == list(x.robot_ids)
    assert repr(c) == unchanged


def test_operator_distribution_and_repeat():
    c = cats(4)
    x = Genotype(("0", "1", "2", "3"), (1, 1, 1, 1), ("0", "1", "2", "3"))

    def run():
        rng = Random(421)
        return [neighbor(x, c, rng) for _ in range(30000)]

    a = run()
    assert a == run()
    counts = Counter(n.operator for n in a)
    for op, p in [("route", 0.5), ("swap", 0.25), ("insert", 0.25)]:
        assert abs(counts[op] / len(a) - p) < 0.015


def test_invalid_structure():
    with pytest.raises(ModelError):
        neighbor(Genotype(("0", "1"), (1, 1), ("0", "0")), cats(2), Random(1))


@pytest.fixture
def individuals(tiny, tiny_catalogs):
    x = deterministic_seeds(tiny, tiny_catalogs)[0]
    p = Individual.from_result(
        evaluate(tiny, tiny_catalogs, x, budget()), tiny_catalogs, 1
    )
    # Synthetic source qualities/IDs isolate rank and selection, not physical tests.
    return tuple(
        replace(
            p, genotype=replace(x, kappa=(i, 1)), j_t=Fraction(i), evaluation_index=i
        )
        for i in (1, 2, 3)
    )


def test_exact_ranks(individuals):
    sources = [FoodSource(p) for p in individuals]
    assert rank_probabilities(sources) == (
        (0, Fraction(6, 11)),
        (1, Fraction(3, 11)),
        (2, Fraction(2, 11)),
    )


def test_rank_statistical_with_replacement(individuals):
    sources = [FoodSource(p) for p in individuals]
    rng = Random(341)
    picks = [choose_source(sources, rng) for _ in range(50000)]
    count = Counter(picks)
    for i, p in enumerate([6 / 11, 3 / 11, 2 / 11]):
        assert abs(count[i] / len(picks) - p) < 0.01
    assert any(a == b for a, b in zip(picks, picks[1:]))


def test_rank_ties_and_reordering(individuals):
    a, b, c = (replace(p, j_t=Fraction(1)) for p in individuals)
    assert [
        i for i, p in rank_probabilities([FoodSource(c), FoodSource(a), FoodSource(b)])
    ] == [1, 2, 0]


@pytest.mark.parametrize("change", ["duplicate", "context", "empty"])
def test_colony_rejects_bad_input(individuals, change):
    a, b, _ = individuals
    with pytest.raises(ModelError):
        if change == "empty":
            choose_source([], Random(1))
        elif change == "duplicate":
            check_colony([FoodSource(a), FoodSource(a)])
        else:
            check_colony([FoodSource(a), FoodSource(replace(b, catalog_id="other"))])


@pytest.mark.parametrize("trial", [-1, True, 1.5])
def test_bad_trial(individuals, trial):
    with pytest.raises(ModelError):
        FoodSource(individuals[0], trial)


def test_invalid_source():
    with pytest.raises(ModelError):
        FoodSource(None)


@pytest.mark.parametrize(
    "value,outcome,trial",
    [
        (0, "IMPROVED", 0),
        (1, "NOT_IMPROVED", 4),
        (2, "NOT_IMPROVED", 4),
        (None, "INVALID_CANDIDATE", 4),
    ],
)
def test_greedy_strict_and_trial(individuals, value, outcome, trial):
    p = individuals[0]
    sources = [FoodSource(p, 3)]
    candidate = None if value is None else replace(individuals[1], j_t=Fraction(value))
    assert replace_source(sources, 0, candidate) == outcome
    assert sources[0].trial == trial
    assert sources[0].individual is (candidate if outcome == "IMPROVED" else p)


def test_distance_tie_break(individuals):
    a, b, _ = individuals
    b = replace(b, j_t=a.j_t, j_l=a.j_l - 1)
    sources = [FoodSource(a, 2)]
    assert replace_source(sources, 0, b) == "IMPROVED"


def test_unique_replacement_even_if_better(individuals):
    a, b, _ = individuals
    sources = [FoodSource(b, 1), FoodSource(a)]
    assert replace_source(sources, 0, a) == "DUPLICATE_SOURCE" and sources[0].trial == 2
    check_colony(sources)


def test_scout_worse_and_archive(individuals):
    a, b, _ = individuals
    archive = EliteArchive()
    archive.offer(a)
    sources = [FoodSource(a, 5)]
    assert replace_source(sources, 0, b, scout=True) == "SCOUT_REPLACED"
    archive.offer(b)
    assert archive.best is a and sources[0].trial == 0
    archive.offer(replace(a, evaluation_index=99))
    assert archive.best is a


def test_scout_failure_and_same_source_keep_trial(individuals):
    a = individuals[0]
    sources = [FoodSource(a, 7)]
    assert replace_source(sources, 0, None, scout=True) == "INVALID_CANDIDATE"
    assert replace_source(sources, 0, a, scout=True) == "DUPLICATE_SOURCE"
    assert sources == [FoodSource(a, 7)]

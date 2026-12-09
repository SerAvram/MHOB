from dataclasses import replace
import pytest
from mhbo_warehouse.errors import LimitReached, ModelError
from mhbo_warehouse.planning.budgets import SearchBudget, SearchLimits, DecoderLimits
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.planning.evaluation import evaluate
from mhbo_warehouse.planning.baseline import canonical_genotype
from mhbo_warehouse.planning.repair import bounded_repair
from mhbo_warehouse.planning.results import Status as S


@pytest.mark.parametrize(
    "key",
    [
        "labels",
        "live_labels",
        "alternatives",
        "evals",
        "decodes",
        "timing_calls",
        "validations",
    ],
)
def test_zero_global_limit_no_partial_plan(line, key):
    catalogs = generate_catalogs(line, SearchBudget()).catalogs
    b = SearchBudget(limits=replace(SearchLimits(), **{key: 0}))
    r = evaluate(line, catalogs, canonical_genotype(line, catalogs), b)
    assert r.status == S.LIMIT and r.plan is None and r.metrics is None and b.live == 0


@pytest.mark.parametrize("key", ["route_searches", "route_expansions", "combinations"])
def test_catalog_limits(line, key):
    r = generate_catalogs(
        line, SearchBudget(limits=replace(SearchLimits(), **{key: 0}))
    )
    assert r.status == S.LIMIT and r.catalogs is None


@pytest.mark.parametrize(
    "kwargs", [{"max_checks": 0}, {"max_reservations": 0}, {"deadline": -1}]
)
def test_resource_deadline_limits(line, kwargs):
    cats = generate_catalogs(line, SearchBudget()).catalogs
    b = SearchBudget(**kwargs)
    r = evaluate(line, cats, canonical_genotype(line, cats), b)
    assert r.status == S.LIMIT and r.plan is None


def test_exact_boundary_and_one_less(line):
    cats = generate_catalogs(line, SearchBudget()).catalogs
    x = canonical_genotype(line, cats)
    initial = SearchBudget()
    assert evaluate(line, cats, x, initial).status == S.VALID
    same = SearchBudget(
        max_checks=initial.checks,
        max_reservations=initial.reservations,
        limits=replace(
            SearchLimits(),
            labels=initial.counts["labels"],
            alternatives=initial.counts["alternatives"],
            live_labels=initial.peak_live,
        ),
    )
    assert evaluate(line, cats, x, same).status == S.VALID
    less = SearchBudget(max_checks=initial.checks - 1)
    assert evaluate(line, cats, x, less).status == S.LIMIT
    assert less.checks <= less.max_checks and less.live == 0


@pytest.mark.parametrize(
    "key",
    [
        "labels",
        "timing_labels",
        "alternatives",
        "timing_alternatives",
        "validator_checks",
    ],
)
def test_nested_limits_not_free(line, key):
    cats = generate_catalogs(line, SearchBudget()).catalogs
    b = SearchBudget()
    r = evaluate(
        line,
        cats,
        canonical_genotype(line, cats),
        b,
        replace(DecoderLimits(), **{key: 0}),
    )
    assert r.status == S.LIMIT and b.checks > 0 and b.live == 0 and b.counts["cut"] == 1


def test_repair_uses_same_eval_budget(blocker):
    cats = generate_catalogs(blocker, SearchBudget()).catalogs
    x = canonical_genotype(blocker, cats)
    b = SearchBudget(limits=replace(SearchLimits(), evals=1))
    fail = evaluate(blocker, cats, x, b)
    assert fail.status == S.INFEASIBLE
    result = bounded_repair(blocker, cats, x, fail, b)
    assert (
        result.status == S.LIMIT
        and b.counts["evals"] == 1
        and b.counts.get("repairs", 0) == 0
    )


def test_bad_budget_parameters():
    with pytest.raises(ModelError):
        SearchLimits(labels=-1)
    with pytest.raises(ModelError):
        DecoderLimits(labels=True)
    with pytest.raises(ModelError):
        SearchBudget().consume(-1)


def test_nested_scope_does_not_reset_global():
    b = SearchBudget(max_checks=3)
    with b.scope(checks=2):
        b.consume(2)
    with b.scope(checks=2):
        b.consume()
        with pytest.raises(LimitReached):
            b.consume()
    assert b.checks == 3

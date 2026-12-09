from dataclasses import replace
from fractions import Fraction as F
from random import Random
import time
import pytest
from mhbo_warehouse.optimization.mhbo import optimize_mhbo_w
from mhbo_warehouse.optimization.population import (
    reference_time,
    deterministic_seeds,
    project_incumbent,
)
from mhbo_warehouse.optimization.workers import (
    improve_workers,
    route_neighbors,
    order_neighbors,
)
from mhbo_warehouse.optimization.elite import EliteArchive
from mhbo_warehouse.planning.context import prepare_context
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.planning.budgets import DecoderLimits
from mhbo_warehouse.planning.evaluation import evaluate
from mhbo_warehouse.domain.robots import TaskPhase
from mhbo_warehouse.errors import LimitReached, ModelError
from mhbo_warehouse.validation.validator import validate
from mhbo_warehouse.io.schemas import encode
from .conftest import config, budget
from .test_operators import ind, catalog


def deterministic(result):
    data = result.report()
    data.pop("counters")
    for row in data["evaluations"]:
        row.pop("seconds")
    return data


def test_real_full_cycle_determinism(tiny, tiny_catalogs):
    original = encode(tiny)
    cat_before = encode(tiny_catalogs)
    b = budget()
    a = optimize_mhbo_w(tiny, tiny_catalogs, b, config(e_init=10), 42)
    b2 = budget()
    z = optimize_mhbo_w(tiny, tiny_catalogs, b2, config(e_init=10), 42)
    assert a.status == "VALID" and a.flights
    assert (
        a.counters["counts"]["encounters"] > 0
        and a.counters["counts"]["accepted_drones"] > 0
    )
    assert a.counters["counts"]["broods"] > 0
    assert len(a.population) == 2 and len({x.genotype for x in a.population}) == 2
    assert deterministic(a) == deterministic(z)
    assert b.counts == b2.counts and b.checks == b2.checks
    assert encode(tiny) == original and encode(tiny_catalogs) == cat_before
    assert validate(tiny, a.plan).status == "VALID"
    for x in a.population:
        assert validate(tiny, x.plan).status == "VALID"
    assert a.termination_reason == "STAGNATION"
    assert all(f["queen_before"] == f["queen_after"] for f in a.flights)
    assert not a.execution_checked


def test_distinct_seed_traces(tiny, tiny_catalogs):
    a = optimize_mhbo_w(tiny, tiny_catalogs, budget(), config(e_init=10, s_hi=1), 1)
    b = optimize_mhbo_w(tiny, tiny_catalogs, budget(), config(e_init=10, s_hi=1), 2)
    assert a.flights != b.flights
    assert a.model_best.quality == b.model_best.quality


@pytest.mark.parametrize("maximum", [0, 1, 2, 4, 7, 10])
def test_exact_eval_limit(tiny, tiny_catalogs, maximum):
    b = budget(maximum)
    r = optimize_mhbo_w(
        tiny, tiny_catalogs, b, config(e_init=4, g_max=30, g_stall=30), 1
    )
    assert b.value("evals") <= maximum
    assert b.value("evals") == b.counts.get("valid", 0) + b.counts.get(
        "fail", 0
    ) + b.counts.get("cut", 0)
    assert len(r.evaluations) == b.value("evals")
    if maximum == 1:
        assert r.degenerate_population
    if maximum:
        assert r.status == "VALID" and validate(tiny, r.plan).status == "VALID"
    else:
        assert r.status == "NO_FEASIBLE_CANDIDATE" and r.plan is None


def test_zero_init_and_zero_flights(tiny, tiny_catalogs):
    b = budget()
    r = optimize_mhbo_w(tiny, tiny_catalogs, b, config(e_init=0), 0)
    assert r.status == "NO_FEASIBLE_CANDIDATE" and b.value("evals") == 0
    r = optimize_mhbo_w(tiny, tiny_catalogs, budget(), config(g_max=0), 0)
    assert r.status == "VALID" and not r.flights and r.termination_reason == "GMAX"


def test_insufficient_population_and_single_mutation_only(tiny, tiny_catalogs):
    r = optimize_mhbo_w(
        tiny,
        tiny_catalogs,
        budget(),
        config(p_max=10, e_init=1, e_fill=0, g_max=1, worker_evals=0),
        1,
    )
    assert r.initial_population_size == 1 and r.degenerate_population
    assert len(r.population) == 2  # forced order mutation adds second distinct genotype
    assert r.counters["counts"]["mutation_only"] == 1
    assert not r.flights[0]["sperm"] and r.counters["counts"]["encounters"] == 0
    assert r.counters["counts"]["broods"] == 1


def test_one_robot_no_mutation(example):
    s, _ = example
    s = replace(
        s, robots=(s.robots[0],), tasks=(s.tasks[0],), assignments=(s.assignments[0],)
    )
    c = generate_catalogs(s, budget()).catalogs
    r = optimize_mhbo_w(s, c, budget(), config(p_max=1), 3)
    assert r.status == "VALID" and r.degenerate_population
    assert r.counters["counts"]["broods"] == 0
    assert r.termination_reason == "NO_APPLICABLE_MUTATION"


def test_no_feasible_population(tiny):
    s = replace(tiny, horizon=1)
    c = generate_catalogs(s, budget()).catalogs
    b = budget()
    r = optimize_mhbo_w(s, c, b, config(e_init=3), 1)
    assert r.status == "NO_FEASIBLE_CANDIDATE" and r.model_best is None
    assert b.value("evals") == 3 and b.counts["fail"] == 3
    assert not r.flights and all(x["quality"] is None for x in r.evaluations)


def test_foreign_context_rejected(tiny, tiny_catalogs):
    s = replace(tiny, context_version=tiny.context_version + 1)
    b = budget()
    r = optimize_mhbo_w(s, tiny_catalogs, b, config(), 1)
    assert r.status == "CONTEXT_MISMATCH" and r.plan is None and b.value("evals") == 0


def test_expired_deadline(tiny, tiny_catalogs):
    r = optimize_mhbo_w(
        tiny, tiny_catalogs, budget(deadline=time.monotonic() - 1), config(), 1
    )
    assert r.status == "NO_FEASIBLE_CANDIDATE" and "deadline" in r.termination_reason


def test_decoder_cut_is_not_fitness(tiny, tiny_catalogs):
    b = budget()
    r = optimize_mhbo_w(
        tiny, tiny_catalogs, b, config(), 1, limits=DecoderLimits(labels=0)
    )
    assert r.status == "NO_FEASIBLE_CANDIDATE" and r.model_best is None
    assert b.counts["cut"] == 1 and b.value("evals") == 1


def test_feasibility_only(tiny):
    s = replace(
        tiny,
        tasks=(),
        assignments=(),
        robots=tuple(
            replace(r, task_id=None, phase=TaskPhase.IDLE) for r in tiny.robots
        ),
    )
    c = generate_catalogs(s, budget()).catalogs
    r = optimize_mhbo_w(s, c, budget(), config(e_init=0), 1)
    assert (
        r.status == "VALID"
        and r.model_best is None
        and r.t_ref is None
        and not r.flights
    )
    assert r.feasibility_result.metrics.mean_flow_seconds is None
    assert validate(s, r.plan).status == "VALID"


def test_reference_time_and_warm_projection(tiny, tiny_catalogs):
    ctx = prepare_context(tiny, budget())
    assert reference_time(ctx, tiny_catalogs, budget()) == 2
    x = deterministic_seeds(tiny, tiny_catalogs)[0]
    plan = evaluate(tiny, tiny_catalogs, x, budget()).plan
    hint, why = project_incumbent(ctx, tiny_catalogs, plan)
    assert hint == x and why == "PROJECTED"
    warm = optimize_mhbo_w(
        tiny, tiny_catalogs, budget(), config(e_init=1, g_max=0), 4, incumbent=plan
    )
    assert (
        warm.evaluations[0]["genotype"] == x and warm.counters["counts"]["evals"] == 1
    )
    assert (
        project_incumbent(ctx, tiny_catalogs, replace(plan, genotype=None))[0] is None
    )
    altered = replace(plan, robots=(plan.robots[0],))
    h, msg = project_incumbent(ctx, tiny_catalogs, altered)
    assert h == x and "FALLBACK" in msg


def test_warm_prefix_elapsed_tref(example):
    from mhbo_warehouse.domain.snapshots import LockedPrefix
    from mhbo_warehouse.domain.robots import BoundaryState, RobotMode

    s, p = example
    r = s.robots[1]
    ops = p.robots[1].operations
    # Entire pickup/move/delivery locked; current state is the initial stopped state.
    prefix = LockedPrefix(
        "2", BoundaryState(0, "A2", r.orientation, TaskPhase.PICKUP, "q2"), ops[:3]
    )
    s = replace(
        s,
        now=5,
        robots=(
            replace(
                r,
                mode=RobotMode.SERVICE,
                service_kind="pickup",
                service_remaining_ticks=5,
            ),
        ),
        tasks=(s.tasks[1],),
        assignments=(s.assignments[1],),
        locked_prefixes=(prefix,),
    )
    ctx = prepare_context(s, budget())
    cats = generate_catalogs(s, budget()).catalogs
    assert (
        reference_time(ctx, cats, budget()) == 7
    )  # prefix delivery tick 70 at quantum .1


def test_worker_first_strict_improvement_and_shared_limit():
    start = ind(("1", "2", "3"), jt=10)
    c = catalog((2, 2, 2))
    a = EliteArchive()
    a.offer(start)
    b = budget()
    seen = []
    improved = []

    def ev(x, family):
        b.charge("evals")
        seen.append((x, family))
        y = replace(start, genotype=x, j_t=F(9 if len(seen) == 1 else 8))
        a.offer(y)
        return y

    out = improve_workers(
        start, c, Random(1), b, 2, ev, lambda x, f: improved.append(x)
    )
    assert (
        b.value("evals") == 2 and len(improved) == 2 and out.j_t == 8 and a.best == out
    )
    assert improved[0].genotype != start.genotype


def test_worker_ties_and_invalid_no_restart_or_repair():
    start = ind()
    c = catalog((1, 1))
    b = budget()
    calls = []

    def ev(x, family):
        b.charge("evals")
        calls.append(x)
        return replace(start, genotype=x)  # equal quality cannot restart

    assert improve_workers(start, c, Random(0), b, 100, ev) is start
    assert len(calls) == 1 and not b.counts.get("repairs")
    b = budget()
    assert (
        improve_workers(start, c, Random(0), b, 0, ev) is start
        and b.value("evals") == 0
    )


def test_worker_archive_survives_limit():
    start = ind(jt=10)
    c = catalog((2, 2))
    archive = EliteArchive()
    archive.offer(start)
    b = budget(1)

    def ev(x, family):
        b.charge("evals")
        improved = replace(start, genotype=x, j_t=F(5))
        archive.offer(improved)
        return improved

    with pytest.raises(LimitReached):
        improve_workers(start, c, Random(1), b, 4, ev)
    assert archive.best.j_t == 5 and b.value("evals") == 1


def test_neighbor_reference_space():
    x = ind(("1", "2", "3")).genotype
    c = catalog((2, 3, 1))
    route = list(route_neighbors(x, c))
    order = list(order_neighbors(x))
    assert len(route) == 3 and len(order) == 4
    for y in route:
        assert sum(a != b for a, b in zip(x.kappa, y.kappa)) == 1 and x.pi == y.pi
    assert len(set(order)) == len(order) and all(
        sorted(y.pi) == sorted(x.pi) for y in order
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("p_max", 0),
        ("e_init", -1),
        ("e_fill", True),
        ("g_stall", 0),
        ("s_max", 0),
        ("s_min", 0),
        ("s_lo", 0.001),
        ("s_hi", 0.1),
        ("alpha_m", 1),
        ("energy", 0),
        ("energy_step", 0),
        ("mutation_probability", 1.1),
        ("s_hi", float("nan")),
    ],
)
def test_invalid_config(field, value):
    with pytest.raises(ModelError):
        config(**{field: value})


def test_standard_config_budget_guard(tiny, tiny_catalogs):
    r = optimize_mhbo_w(tiny, tiny_catalogs, budget(3), config(boundary_test=False), 1)
    assert r.status == "INVALID_INPUT"


def test_real_worker_route_improvement(tiny):
    from decimal import Decimal as D
    from mhbo_warehouse.domain.graph import Vertex, Edge
    from mhbo_warehouse.resources.model import Resource, ResourceBinding
    from mhbo_warehouse.optimization.population import Individual

    v = Vertex("D0", D(1), D(1), D(".4"))
    edges = (
        Edge("AD", "A0", "D0", D(2).sqrt(), D(1), D(1)),
        Edge("DC", "D0", "C0", D(2).sqrt(), D(1), D(1)),
    )
    rm = replace(
        tiny.resource_map,
        resources=tiny.resource_map.resources
        + (Resource("D0", 1), Resource("AD", 1), Resource("DC", 1)),
        vertex_bindings=tiny.resource_map.vertex_bindings
        + (ResourceBinding("D0", ("D0",)),),
        edge_bindings=tiny.resource_map.edge_bindings
        + tuple(ResourceBinding(e.id, (e.id,)) for e in edges),
        holding=tiny.resource_map.holding + ("D0",),
    )
    s = replace(
        tiny,
        robots=(tiny.robots[0],),
        tasks=(replace(tiny.tasks[0], delivery="C0"),),
        assignments=(tiny.assignments[0],),
        graph=replace(
            tiny.graph,
            vertices=tiny.graph.vertices + (v,),
            edges=tiny.graph.edges + edges,
        ),
        resource_map=rm,
        horizon=25,
    )
    c = generate_catalogs(s, budget()).catalogs
    x = deterministic_seeds(s, c)[0]
    long = replace(x, kappa=(2,))
    b = budget()
    base = evaluate(s, c, long, b)
    start = Individual.from_result(base, c, b.value("evals"))
    archive = EliteArchive()
    archive.offer(start)

    def ev(y, family):
        decoded = evaluate(s, c, y, b)
        if decoded.status != "VALID":
            return None
        person = Individual.from_result(decoded, c, b.value("evals"))
        archive.offer(person)
        return person

    best = improve_workers(start, c, Random(0), b, 2, ev)
    assert best.j_t < start.j_t and best.genotype.kappa == (1,)
    assert validate(s, best.plan).status == "VALID"


def test_real_corridor_worker_improvement():
    from pathlib import Path
    from mhbo_warehouse.io.schemas import load_snapshot

    s = load_snapshot(
        Path(__file__).resolve().parents[2] / "examples/mhbo_corridor.scenario.json"
    )
    b = budget(16)
    c = generate_catalogs(s, b).catalogs
    cfg = config(
        p_max=4, e_init=8, e_fill=2, g_max=2, worker_evals=1, s_max=3, s_hi=1.0
    )
    r = optimize_mhbo_w(s, c, b, cfg, 42)
    assert r.status == "VALID" and b.counts["worker_improvements"] >= 1
    assert validate(s, r.plan).status == "VALID"


def test_reference_time_minimum_quantum_and_elapsed(tiny):
    from decimal import Decimal as D

    s = replace(
        tiny,
        robots=(tiny.robots[0],),
        tasks=(replace(tiny.tasks[0], delivery="A0"),),
        assignments=(tiny.assignments[0],),
    )
    c = generate_catalogs(s, budget()).catalogs
    assert reference_time(prepare_context(s, budget()), c, budget()) == 1
    s = replace(
        s,
        now=3,
        horizon=8,
        tasks=(replace(s.tasks[0], release_tick=1, pickup_seconds=D(1)),),
    )
    c = generate_catalogs(s, budget()).catalogs
    assert (
        reference_time(prepare_context(s, budget()), c, budget()) == 3
    )  # elapsed2 + pickup1


def test_seed_order_with_return_only(tiny):
    # Return-only ID 0 precedes active ID 1 in ID-order, but follows in release-order.
    s = replace(
        tiny,
        robots=(
            replace(tiny.robots[0], phase=TaskPhase.IDLE, task_id=None),
            tiny.robots[1],
        ),
        tasks=(tiny.tasks[1],),
        assignments=(tiny.assignments[1],),
    )
    c = generate_catalogs(s, budget()).catalogs
    seeds = deterministic_seeds(s, c)
    assert seeds[0].pi == ("0", "1") and seeds[1].pi == ("1", "0")
    assert seeds[2].pi == ("0", "1")  # equal free mission durations, ID tie

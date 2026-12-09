from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction
import pytest
from mhbo_warehouse.planning.budgets import SearchBudget
from mhbo_warehouse.planning.catalogs import (
    generate_catalogs,
    explicit_catalogs,
    verify_catalogs,
)
from mhbo_warehouse.planning.context import prepare_context, fingerprint
from mhbo_warehouse.planning.baseline import plan_baseline, canonical_genotype
from mhbo_warehouse.planning.evaluation import evaluate
from mhbo_warehouse.planning.repair import bounded_repair, repair_neighbors
from mhbo_warehouse.planning.results import Status as S
from mhbo_warehouse.domain.plans import Genotype, OperationKind as K
from mhbo_warehouse.resources.reservations import ResourceReservation as R
from mhbo_warehouse.resources.intervals import TimeInterval as I
from mhbo_warehouse.validation.validator import validate
from mhbo_warehouse.errors import ModelError


def run(s):
    b = SearchBudget(max_checks=5_000_000, max_reservations=1_000_000)
    result, catalogs = plan_baseline(s, b)
    return result, catalogs, b


def test_three_robots_reference_catalog_generated_timing(example):
    s, _ = example
    b = SearchBudget()
    context = prepare_context(s, b)
    g = generate_catalogs(s, b, context=context).catalogs
    assert g.for_robot("2")[0].edges == ("A2B2", "B2P2")
    reference = explicit_catalogs(
        context,
        {
            "1": (("A1B1", "B1P1"),),
            "2": (("A2U", "UV", "VB2", "B2P2"), ("A2B2", "B2P2")),
            "3": (("A3B3", "B3P3"),),
        },
        b,
    )
    x = Genotype(("1", "2", "3"), (1, 2, 1), ("2", "1", "3"))
    result = evaluate(s, reference, x, b)
    assert result.status == S.VALID, result
    assert result.metrics.mean_flow_seconds == Fraction(62, 5)
    assert result.metrics.remaining_distance_m == 18
    assert dict(result.metrics.parking_ticks) == {"2": 100, "1": 154, "3": 208}
    checked = validate(s, result.plan)
    z = sorted(
        (r.owner, r.protected.start, r.protected.end)
        for r in checked.reservations.reservations
        if r.resource_id == "Z"
    )
    assert z == [("robot:1", 62, 116), ("robot:2", 8, 62), ("robot:3", 116, 170)]
    assert b.counts["evals"] == b.counts["decodes"] == 1 and b.live == 0
    assert g.catalog_id != reference.catalog_id


def test_baseline_generates_not_loads(line):
    result, c, b = run(line)
    assert result.status == S.VALID and result.plan.genotype.kappa == (1,)
    assert result.metrics.mean_flow_seconds is None
    assert result.metrics.parking_ticks == (("1", 4),)
    assert result.feasibility_only and b.counts["valid"] == 1


def test_catalog_alternative_and_stability(diamond):
    c = generate_catalogs(diamond, SearchBudget()).catalogs
    d = generate_catalogs(diamond, SearchBudget()).catalogs
    assert c == d and len(c.for_robot("1")) == 2
    assert c.for_robot("1")[0].edges == ("AB", "BC")
    assert c.for_robot("1")[1].edges == ("AD", "DC")
    assert (
        len(generate_catalogs(diamond, SearchBudget(), 1).catalogs.for_robot("1")) == 1
    )


@pytest.mark.parametrize("change", ["disconnected", "direction", "turn"])
def test_catalog_rejects_impossible(diamond, change):
    s = diamond
    if change == "disconnected":
        s = replace(s, robots=(replace(s.robots[0], parking="A", vertex="C"),))
    if change == "direction":
        s = replace(s, robots=(replace(s.robots[0], parking="A", vertex="B"),))
    if change == "turn":
        vs = tuple(
            replace(v, allowed_orientations=(D(0),)) if v.id in ("A", "B", "D") else v
            for v in s.graph.vertices
        )
        s = replace(
            s,
            graph=replace(s.graph, vertices=vs),
            robots=(replace(s.robots[0], orientation=D("1.57")),),
        )
    r = generate_catalogs(s, SearchBudget())
    assert r.status == S.INVALID_INPUT and r.catalogs is None


def test_idle_zero_mission(line):
    s = replace(line, robots=(replace(line.robots[0], vertex="C"),))
    r, c, b = run(s)
    assert r.status == S.VALID and c.robots == ()
    assert r.plan.robots[0].operations[0].kind == K.PARK
    assert r.metrics.mean_flow_seconds is None


@pytest.mark.parametrize("mutation", ["version", "content", "catalog_version"])
def test_context_digest_catches_staleness(line, mutation):
    cats = generate_catalogs(line, SearchBudget()).catalogs
    new = (
        replace(line, context_version=2)
        if mutation == "version"
        else replace(line, horizon=11)
        if mutation == "content"
        else replace(line, catalog_version="v2")
    )
    r = evaluate(new, cats, canonical_genotype(line, cats), SearchBudget())
    assert r.status == S.CONTEXT_MISMATCH and r.plan is None


@pytest.mark.parametrize(
    "x",
    [
        Genotype(("1",), (0,), ("1",)),
        Genotype(("1",), (2,), ("1",)),
        Genotype(("1",), (1,), ("1", "1")),
        Genotype((), (), ()),
        Genotype(("2",), (1,), ("2",)),
    ],
)
def test_invalid_genotype(line, x):
    cats = generate_catalogs(line, SearchBudget()).catalogs
    b = SearchBudget()
    r = evaluate(line, cats, x, b)
    assert r.status == S.INVALID_GENOTYPE and r.metrics is None
    assert b.counts["evals"] == b.counts["fail"] == 1


def test_initial_hold_order_and_repair(blocker):
    c = generate_catalogs(blocker, SearchBudget()).catalogs
    x = canonical_genotype(blocker, c)
    before = fingerprint(blocker)
    b = SearchBudget()
    fail = evaluate(blocker, c, x, b)
    assert (
        fail.status == S.INFEASIBLE and fail.failed_robot == "1" and fail.blocker == "2"
    )
    assert fail.plan is None
    repaired = bounded_repair(blocker, c, x, fail, b, 4)
    assert repaired.status == S.VALID and repaired.genotype.pi == ("2", "1")
    assert b.counts["repairs"] == 1 and b.counts["evals"] == 2
    assert fingerprint(blocker) == before
    again = evaluate(blocker, c, x, SearchBudget())
    assert again == fail
    assert validate(blocker, repaired.plan).status.value == "VALID"
    assert tuple(repair_neighbors(c, x, fail)) == (replace(x, pi=("2", "1")),)


def test_other_route_avoids_blocked_edge(diamond):
    s = replace(
        diamond,
        horizon=20,
        external_reservations=(R("AB", "obstacle", "closure", "edge:AB", I(0, None)),),
    )
    b = SearchBudget()
    cats = generate_catalogs(s, b).catalogs
    x = canonical_genotype(s, cats)
    fail = evaluate(s, cats, x, b)
    assert fail.status == S.INFEASIBLE
    repair = bounded_repair(s, cats, x, fail, b, 3)
    assert repair.status == S.VALID and repair.genotype.kappa == (2,)
    assert b.counts["repairs"] == 1


def test_no_repair_invalid_input(line):
    cats = generate_catalogs(line, SearchBudget()).catalogs
    x = canonical_genotype(line, cats)
    s = replace(line, horizon=0)
    b = SearchBudget()
    fail = evaluate(s, cats, x, b)
    assert bounded_repair(s, cats, x, fail, b) == fail
    assert b.counts.get("repairs", 0) == 0


def test_catalog_tamper_detected(line):
    b = SearchBudget()
    context = prepare_context(line, b)
    cats = generate_catalogs(line, b).catalogs
    rc = cats.robots[0]
    bad = replace(
        cats, robots=(replace(rc, routes=(replace(rc.routes[0], free_ticks=1),)),)
    )
    with pytest.raises(ModelError):
        verify_catalogs(context, bad, b)


def test_explicit_catalog_duplicates_rejected(line):
    b = SearchBudget()
    context = prepare_context(line, b)
    with pytest.raises(ModelError):
        explicit_catalogs(context, {"1": (("AB", "BC"), ("AB", "BC"))}, b)


def test_deterministic_result_and_input_immutable(line):
    initial = fingerprint(line)
    a, c, _ = run(line)
    b, d, _ = run(line)
    assert a == b and c == d and fingerprint(line) == initial


def test_baseline_release_order(example):
    s, _ = example
    s = replace(
        s,
        tasks=tuple(
            replace(q, release_tick=-2 if q.id == "q2" else -1) for q in s.tasks
        ),
    )
    cats = generate_catalogs(s, SearchBudget()).catalogs
    assert canonical_genotype(s, cats).pi == ("2", "1", "3")


def test_explicit_unknown_edge_has_model_error(line):
    budget = SearchBudget()
    context = prepare_context(line, budget)
    with pytest.raises(ModelError):
        explicit_catalogs(context, {"1": (("missing",),)}, budget)

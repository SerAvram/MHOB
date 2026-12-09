from dataclasses import replace
from time import monotonic
import pytest
from mhbo_warehouse.optimization.abc import optimize_dabc
from mhbo_warehouse.optimization.abc_colony import check_colony
from mhbo_warehouse.optimization.mhbo import optimize_mhbo_w
from mhbo_warehouse.optimization.population import Individual
from mhbo_warehouse.planning.results import DecodeResult, Status
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.planning.budgets import DecoderLimits
from mhbo_warehouse.io.schemas import encode, dump_plan, load_plan
from mhbo_warehouse.validation.validator import validate
from mhbo_warehouse.errors import ModelError
from .conftest import budget, config


def test_real_all_phases_unique_repeat(tiny, tiny_catalogs, tmp_path):
    before = encode(tiny)
    cb = encode(tiny_catalogs)
    cfg = config(trial_limit=1, max_cycles=2)
    a = optimize_dabc(tiny, tiny_catalogs, budget(60), cfg, 42)
    b = optimize_dabc(tiny, tiny_catalogs, budget(60), cfg, 42)
    assert a.status == b.status == "VALID"
    assert (
        a.plan == b.plan and a.events == b.events and a.search_counts == b.search_counts
    )
    assert a.counters["counts"] == b.counters["counts"]
    assert {e["phase"] for e in a.events} == {"employed", "onlooker", "scout"}
    assert a.search_counts["cycles_completed"] == 2
    assert a.search_counts["scout_attempts"] == 2 * len(a.sources)
    check_colony(a.sources)
    assert encode(tiny) == before and encode(tiny_catalogs) == cb
    out = tmp_path / "plan.json"
    dump_plan(a.plan, out)
    assert validate(tiny, load_plan(out)).status == "VALID"
    assert not a.execution_checked
    assert a.initialization["remaining_evals"] == 60 - a.initialization["evals"]
    assert (
        a.counters["counts"]["evals"]
        == a.counters["counts"]["misses"]
        == len(a.evaluations)
    )
    assert a.search_counts["repeated_genotypes"] > 0


@pytest.mark.parametrize("cap", [0, 1, 2, 4, 6, 10])
def test_global_cut_preserves_best(tiny, tiny_catalogs, cap):
    r = optimize_dabc(tiny, tiny_catalogs, budget(cap), config(max_cycles=5), 7)
    assert r.search_counts["evals"] <= cap
    assert r.status == ("NO_FEASIBLE_CANDIDATE" if cap == 0 else "VALID")
    if cap:
        assert validate(tiny, r.plan).status == "VALID"
    assert r.search_counts["evals"] == len(r.evaluations)


def test_init_partial_one_and_duplicates(tiny, tiny_catalogs):
    r = optimize_dabc(tiny, tiny_catalogs, budget(), config(e_init=3, max_cycles=0), 3)
    assert r.initial_sources == 1 and r.initialization["evals"] == 3
    assert r.initialization["repeated_genotypes"] == 2


def test_init_zero(tiny, tiny_catalogs):
    r = optimize_dabc(tiny, tiny_catalogs, budget(), config(e_init=0), 2)
    assert r.status == "NO_FEASIBLE_CANDIDATE" and r.plan is None and not r.sources


def test_no_valid(tiny):
    s = replace(tiny, horizon=1)
    c = generate_catalogs(s, budget()).catalogs
    r = optimize_dabc(s, c, budget(), config(), 1)
    assert r.status == "NO_FEASIBLE_CANDIDATE" and r.model_best is None
    assert r.initialization["rejected_evals"] == 4


def test_context_mismatch(tiny, tiny_catalogs):
    r = optimize_dabc(replace(tiny, id="other"), tiny_catalogs, budget(), config(), 1)
    assert r.status == "CONTEXT_MISMATCH" and not r.sources


def test_expired_deadline(tiny, tiny_catalogs):
    r = optimize_dabc(
        tiny, tiny_catalogs, budget(deadline=monotonic() - 1), config(), 1
    )
    assert r.status == "NO_FEASIBLE_CANDIDATE" and "deadline" in r.termination_reason


def test_local_decoder_cut(tiny, tiny_catalogs):
    r = optimize_dabc(
        tiny, tiny_catalogs, budget(), config(), 1, limits=DecoderLimits(labels=0)
    )
    assert r.status == "NO_FEASIBLE_CANDIDATE" and r.counters["counts"]["cut"] == 1


def test_single_no_neighbor_not_eval(tiny):
    s = replace(
        tiny,
        robots=tiny.robots[:1],
        tasks=tiny.tasks[:1],
        assignments=tiny.assignments[:1],
    )
    c = generate_catalogs(s, budget()).catalogs
    r = optimize_dabc(
        s,
        c,
        budget(),
        config(n_sources=1, e_init=1, max_cycles=1, n_onlookers=2, trial_limit=1),
        1,
    )
    assert r.status == "VALID" and r.search_counts["no_neighbor"] == 3
    assert r.search_counts["evals"] == 2 and r.search_counts["scout_attempts"] == 1
    assert r.sources[0].trial == 3  # duplicate scout did not reset stagnation


def test_no_deliveries_feasibility(tiny):
    from mhbo_warehouse.domain.robots import TaskPhase

    s = replace(
        tiny,
        assignments=(),
        tasks=(),
        robots=tuple(
            replace(r, task_id=None, phase=TaskPhase.IDLE) for r in tiny.robots
        ),
    )
    c = generate_catalogs(s, budget()).catalogs
    r = optimize_dabc(s, c, budget(), config(), 4)
    assert r.status == "VALID" and r.termination_reason == "FEASIBILITY_ONLY"
    assert r.model_best is None and not r.sources and not r.events
    assert r.feasibility_result.metrics.mean_flow_seconds is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("n_sources", 0),
        ("n_onlookers", -1),
        ("trial_limit", 0),
        ("max_cycles", True),
        ("e_init", -1),
        ("r_max", 1.2),
        ("boundary_test", 1),
    ],
)
def test_config_validation(field, value):
    with pytest.raises(ModelError):
        config(**{field: value})


def test_half_init_convention_applies_both(tiny, tiny_catalogs):
    from optimization.conftest import config as mhbo_config

    for init, valid in [(4, True), (5, False)]:
        a = optimize_dabc(
            tiny, tiny_catalogs, budget(8), config(e_init=init, boundary_test=False), 1
        )
        m = optimize_mhbo_w(
            tiny,
            tiny_catalogs,
            budget(8),
            mhbo_config(e_init=init, boundary_test=False),
            1,
        )
        assert (a.status != "INVALID_INPUT") == valid
        assert (m.status != "INVALID_INPUT") == valid


def test_invalid_result_cannot_be_individual(tiny_catalogs):
    with pytest.raises(ModelError):
        Individual.from_result(DecodeResult(Status.INFEASIBLE), tiny_catalogs, 1)


def test_config_id_changes():
    assert config().config_id == config().config_id
    assert config().config_id != config(n_onlookers=4).config_id


def test_real_alternatives_all_phases_and_improvement():
    from pathlib import Path
    from mhbo_warehouse.io.schemas import load_snapshot

    s = load_snapshot(
        Path(__file__).resolve().parents[2] / "examples/dabc_alternatives.scenario.json"
    )
    b = budget(24)
    c = generate_catalogs(s, b).catalogs
    assert any(len(r.routes) > 1 for r in c.robots)
    r = optimize_dabc(
        s,
        c,
        b,
        config(
            n_sources=3,
            n_onlookers=3,
            trial_limit=1,
            max_cycles=2,
            e_init=6,
            boundary_test=False,
        ),
        42,
    )
    assert r.status == "VALID" and validate(s, r.plan).status == "VALID"
    assert all(
        r.search_counts[p + "_evals"] > 0 for p in ("employed", "onlooker", "scout")
    )
    assert r.search_counts["strict_improvements"] > 0
    assert any(e["outcome"] == "SCOUT_REPLACED" for e in r.events)
    assert r.counters["counts"]["decodes"] == r.search_counts["evals"]


def test_real_greedy_from_long_route(monkeypatch):
    """Force only the initial test seed; both candidate plans use real D0/VALIDATE."""
    import mhbo_warehouse.optimization.abc as mod
    from pathlib import Path
    from mhbo_warehouse.io.schemas import load_snapshot
    from mhbo_warehouse.optimization.population import deterministic_seeds

    s = load_snapshot(
        Path(__file__).resolve().parents[2] / "examples/dabc_alternatives.scenario.json"
    )
    s = replace(
        s, robots=s.robots[:1], tasks=s.tasks[:1], assignments=s.assignments[:1]
    )
    b = budget(10)
    c = generate_catalogs(s, b).catalogs
    x = replace(deterministic_seeds(s, c)[0], kappa=(2,))
    monkeypatch.setattr(mod, "deterministic_seeds", lambda s, c: (x,))
    r = optimize_dabc(
        s,
        c,
        b,
        config(n_sources=1, e_init=1, n_onlookers=0, trial_limit=99, max_cycles=1),
        42,
    )
    assert r.events[0]["outcome"] == "IMPROVED"
    assert r.genotype.kappa == (1,) and len(r.elite_history) == 2
    assert r.elite_history[-1]["quality"] < r.elite_history[0]["quality"]
    assert validate(s, r.plan).status == "VALID"

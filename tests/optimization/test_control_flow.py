"""Synthetic objective oracles isolate control flow; real D0 tests are separate.
No oracle/mock is shipped in the production optimizer or used in profiles.
"""

from dataclasses import replace
from fractions import Fraction
from mhbo_warehouse.planning.evaluation import evaluate
from mhbo_warehouse.planning.results import DecodeResult, Status, issue
from mhbo_warehouse.optimization.mhbo import optimize_mhbo_w
from mhbo_warehouse.optimization.population import deterministic_seeds
from .conftest import config, budget


def oracle(monkeypatch, tiny, cats, values):
    """A scripted scalar objective over a real plan template, for selection tests only."""
    import mhbo_warehouse.optimization.mhbo as mod

    base = evaluate(tiny, cats, deterministic_seeds(tiny, cats)[0], budget())
    calls = []

    def fn(s, c, x, b, limits):
        from mhbo_warehouse.errors import LimitReached

        try:
            b.charge("evals")
        except LimitReached as exc:
            return DecodeResult(Status.LIMIT, issues=issue(str(exc), "SEARCH_LIMIT"))
        value = values[min(len(calls), len(values) - 1)]
        calls.append(x)
        b.counts["misses"] = b.counts.get("misses", 0) + 1
        if value is None:
            b.counts["fail"] = b.counts.get("fail", 0) + 1
            return DecodeResult(
                Status.INFEASIBLE,
                genotype=x,
                failed_robot=x.robot_ids[0],
                blocker=x.robot_ids[-1],
                issues=issue("blocked", "RESOURCE_BLOCKED"),
            )
        b.counts["valid"] = b.counts.get("valid", 0) + 1
        return replace(
            base,
            genotype=x,
            plan=replace(base.plan, genotype=x),
            metrics=replace(base.metrics, mean_flow_seconds=Fraction(value)),
        )

    monkeypatch.setattr(mod, "evaluate", fn)
    import mhbo_warehouse.planning.repair as repair

    monkeypatch.setattr(repair, "evaluate", fn)
    return calls


def test_refill_improvement_is_next_queen(monkeypatch, tiny, tiny_catalogs):
    import mhbo_warehouse.optimization.mhbo as mod

    oracle(monkeypatch, tiny, tiny_catalogs, [10, None, 2, 2, 2])
    x = deterministic_seeds(tiny, tiny_catalogs)[0]
    monkeypatch.setattr(mod, "random_genotype", lambda c, r: replace(x, pi=x.pi[::-1]))
    r = optimize_mhbo_w(
        tiny,
        tiny_catalogs,
        budget(),
        config(e_init=1, e_fill=1, worker_evals=0, r_max=0, g_max=1),
        1,
    )
    assert r.status == "VALID" and r.model_best.j_t == 2
    assert r.population[0].j_t == 2 and r.counters["counts"]["refill_evals"] == 1
    assert r.flights[0]["quality_after"][0] == 2 and r.flights[0]["stall"] == 0


def test_partial_worker_improvement_survives_global_cut(
    monkeypatch, tiny, tiny_catalogs
):
    oracle(monkeypatch, tiny, tiny_catalogs, [10, 9, 8])
    b = budget(3)
    r = optimize_mhbo_w(
        tiny, tiny_catalogs, b, config(e_init=1, worker_evals=5, r_max=0), 7
    )
    assert r.status == "VALID" and r.model_best.j_t == 8
    assert r.counters["counts"]["worker_improvements"] == 1
    assert r.population[0].j_t == 8 and "limit" in r.termination_reason
    assert [h["quality"][0] for h in r.elite_history] == [10, 9, 8]


def test_init_repair_shares_einit(monkeypatch, tiny, tiny_catalogs):
    calls = oracle(monkeypatch, tiny, tiny_catalogs, [None, None, 5])
    b = budget(20)
    r = optimize_mhbo_w(tiny, tiny_catalogs, b, config(e_init=2, r_max=5, g_max=0), 1)
    assert len(calls) == 2 and b.value("evals") == 2
    assert r.status == "NO_FEASIBLE_CANDIDATE" and b.value("repairs") == 1
    assert [e["phase"] for e in r.evaluations] == [
        "initialization",
        "initialization:repair",
    ]


def test_repair_valid_is_offered_and_actual_genotype(monkeypatch, tiny, tiny_catalogs):
    calls = oracle(monkeypatch, tiny, tiny_catalogs, [None, 5])
    r = optimize_mhbo_w(
        tiny, tiny_catalogs, budget(), config(e_init=2, r_max=1, g_max=0), 1
    )
    assert r.status == "VALID" and r.model_best.genotype == calls[1] != calls[0]
    assert r.model_best.j_t == 5 and r.initial_population_size == 1


def test_refill_includes_repair_cap(monkeypatch, tiny, tiny_catalogs):
    calls = oracle(monkeypatch, tiny, tiny_catalogs, [10, None, None, None])
    # Disable brood repair only via no RESOURCE_BLOCKED? Keep Rmax=1; sequence spends
    # brood + its repair, then refill has Efill=1 and cannot start another repair.
    r = optimize_mhbo_w(
        tiny,
        tiny_catalogs,
        budget(),
        config(e_init=1, e_fill=1, worker_evals=0, r_max=1, g_max=1),
        1,
    )
    assert r.status == "VALID" and r.counters["counts"]["refill_evals"] == 1
    assert r.counters["counts"]["evals"] == 4 and len(calls) == 4
    assert "REFILL_CAP_REACHED_DURING_REPAIR" in r.diagnostics


def test_failed_worker_never_repairs(monkeypatch, tiny, tiny_catalogs):
    oracle(monkeypatch, tiny, tiny_catalogs, [10, 9, None, None])
    r = optimize_mhbo_w(
        tiny,
        tiny_catalogs,
        budget(),
        config(e_init=1, e_fill=0, worker_evals=2, r_max=10, g_max=1),
        1,
    )
    assert r.status == "VALID" and r.model_best.j_t == 9
    assert r.counters["counts"].get("repairs", 0) == 0
    assert any(
        e["status"] == "INFEASIBLE_DECODE" and e["phase"] == "Worder"
        for e in r.evaluations
    )


def test_empty_sperm_forced_mutation(monkeypatch, tiny, tiny_catalogs):
    oracle(monkeypatch, tiny, tiny_catalogs, [1, 1, 1] + [1000] * 20)
    r = optimize_mhbo_w(
        tiny,
        tiny_catalogs,
        budget(),
        config(e_init=10, g_max=1, worker_evals=0, mutation_probability=0, e_fill=0),
        42,
    )
    assert r.initial_population_size == 2
    assert r.counters["counts"]["encounters"] == 1
    assert r.counters["counts"]["accepted_drones"] == 0
    assert (
        r.counters["counts"]["mutation_only"] == 1
        and r.counters["counts"]["mutation_attempts"] == 1
    )
    assert r.flights[0]["offspring"][0]["parent"] is None


def test_init_duplicates_paid(monkeypatch, tiny, tiny_catalogs):
    calls = oracle(monkeypatch, tiny, tiny_catalogs, [10])
    r = optimize_mhbo_w(tiny, tiny_catalogs, budget(), config(e_init=3, g_max=0), 1)
    assert len(calls) == 3 and r.initial_population_size == 1
    assert r.counters["counts"]["repeated_genotypes"] == 2

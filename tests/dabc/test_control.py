"""Scripted EVAL qualities test selection only; real D0 tests live separately."""

from dataclasses import replace
from fractions import Fraction
import pytest
from mhbo_warehouse.planning.evaluation import evaluate
from mhbo_warehouse.planning.results import DecodeResult, Status, issue
from mhbo_warehouse.optimization.abc import optimize_dabc
from mhbo_warehouse.optimization.population import deterministic_seeds
from .conftest import config, budget


def oracle(monkeypatch, s, c, values):
    import mhbo_warehouse.optimization.abc as mod
    import mhbo_warehouse.planning.repair as repair
    from mhbo_warehouse.errors import LimitReached

    x = deterministic_seeds(s, c)[0]
    base = evaluate(s, c, x, budget())
    calls = []

    def fn(s, c, x, b, limits):
        try:
            b.charge("evals")
        except LimitReached as exc:
            return DecodeResult(Status.LIMIT, issues=issue(str(exc)))
        value = values[min(len(calls), len(values) - 1)]
        calls.append(x)
        b.counts["misses"] = b.counts.get("misses", 0) + 1
        if isinstance(value, Status):
            b.counts["cut"] = b.counts.get("cut", 0) + 1
            return DecodeResult(
                value,
                genotype=x,
                issues=issue(
                    "forced local cut" if value == Status.LIMIT else "fatal invariant"
                ),
            )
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
    monkeypatch.setattr(repair, "evaluate", fn)
    return mod, calls


@pytest.mark.parametrize("phase", ["employed", "onlooker"])
@pytest.mark.parametrize(
    "value,improved", [(5, True), (10, False), (20, False), (None, False)]
)
def test_greedy_phase(monkeypatch, tiny, tiny_catalogs, phase, value, improved):
    mod, calls = oracle(
        monkeypatch,
        tiny,
        tiny_catalogs,
        [10] + ([10] if phase == "onlooker" else []) + [value],
    )
    r = optimize_dabc(
        tiny,
        tiny_catalogs,
        budget(),
        config(
            n_sources=1,
            e_init=1,
            n_onlookers=int(phase == "onlooker"),
            max_cycles=1,
            r_max=9,
            trial_limit=99,
        ),
        1,
    )
    assert r.sources[0].individual.j_t == (5 if improved else 10)
    assert r.sources[0].trial == (0 if improved else (2 if phase == "onlooker" else 1))
    assert r.events[-1]["phase"] == phase
    assert len(calls) == (
        3 if phase == "onlooker" else 2
    )  # no repair for local failure


def test_onlooker_repeats_slot_and_reranks(monkeypatch, tiny, tiny_catalogs):
    oracle(monkeypatch, tiny, tiny_catalogs, [10, 10, 9, 8, 7])
    r = optimize_dabc(
        tiny,
        tiny_catalogs,
        budget(),
        config(
            n_sources=1, e_init=1, n_onlookers=3, max_cycles=1, r_max=0, trial_limit=99
        ),
        1,
    )
    assert [e["slot"] for e in r.events if e["phase"] == "onlooker"] == [0, 0, 0]
    assert r.search_counts["onlooker_evals"] == 3 and r.sources[0].trial == 0
    assert [h["quality"][0] for h in r.elite_history] == [10, 9, 8, 7]


@pytest.mark.parametrize("scout_value", [20, None, 5])
def test_scout_one_attempt_elite_and_trial(
    monkeypatch, tiny, tiny_catalogs, scout_value
):
    mod, calls = oracle(monkeypatch, tiny, tiny_catalogs, [10, 10, scout_value])
    x = deterministic_seeds(tiny, tiny_catalogs)[0]
    monkeypatch.setattr(mod, "random_genotype", lambda c, r: replace(x, pi=x.pi[::-1]))
    r = optimize_dabc(
        tiny,
        tiny_catalogs,
        budget(),
        config(
            n_sources=1, e_init=1, n_onlookers=0, max_cycles=1, trial_limit=1, r_max=10
        ),
        1,
    )
    assert len(calls) == 3 and r.search_counts["scout_attempts"] == 1
    assert r.sources[0].trial == (1 if scout_value is None else 0)
    assert r.model_best.j_t == (5 if scout_value == 5 else 10)
    assert r.sources[0].individual.j_t == (10 if scout_value is None else scout_value)


def test_scout_threshold_not_reached(monkeypatch, tiny, tiny_catalogs):
    oracle(monkeypatch, tiny, tiny_catalogs, [10])
    r = optimize_dabc(
        tiny,
        tiny_catalogs,
        budget(),
        config(n_sources=1, e_init=1, n_onlookers=0, max_cycles=1, trial_limit=2),
        1,
    )
    assert r.search_counts["scout_attempts"] == 0


@pytest.mark.parametrize("cap", [1, 2, 3])
def test_interrupt_in_each_phase(monkeypatch, tiny, tiny_catalogs, cap):
    oracle(monkeypatch, tiny, tiny_catalogs, [10, 9, 8])
    r = optimize_dabc(
        tiny,
        tiny_catalogs,
        budget(cap),
        config(
            n_sources=1, e_init=1, n_onlookers=2, max_cycles=2, trial_limit=1, r_max=0
        ),
        1,
    )
    assert r.status == "VALID" and r.model_best.j_t == 11 - cap
    assert len(r.evaluations) == cap and "limit" in r.termination_reason


def test_interrupted_decode_retains_elite(monkeypatch, tiny, tiny_catalogs):
    oracle(monkeypatch, tiny, tiny_catalogs, [10, Status.LIMIT])
    r = optimize_dabc(tiny, tiny_catalogs, budget(), config(n_sources=1, e_init=1), 1)
    assert r.status == "VALID" and r.model_best.j_t == 10
    assert r.sources[0].trial == 1 and r.events[-1]["outcome"] == "INTERRUPTED"


def test_fatal_validator_not_silently_accepted(monkeypatch, tiny, tiny_catalogs):
    oracle(monkeypatch, tiny, tiny_catalogs, [10, Status.VALIDATION_FAILED])
    r = optimize_dabc(tiny, tiny_catalogs, budget(), config(n_sources=1, e_init=1), 1)
    assert r.status == "VALIDATION_FAILED" and r.model_best.j_t == 10


@pytest.mark.parametrize("cap,valid", [(1, False), (2, True)])
def test_init_repair_paid_and_einit_bound(monkeypatch, tiny, tiny_catalogs, cap, valid):
    mod, calls = oracle(monkeypatch, tiny, tiny_catalogs, [None, 5])
    r = optimize_dabc(
        tiny,
        tiny_catalogs,
        budget(),
        config(n_sources=1, e_init=cap, max_cycles=0, r_max=3),
        1,
    )
    assert len(calls) == cap and (r.status == "VALID") == valid
    assert r.initialization["evals"] == cap
    if valid:
        assert r.sources[0].individual.genotype == calls[-1]
        assert r.evaluations[-1]["phase"] == "initialization:repair"


def test_duplicate_paid_but_not_inserted(monkeypatch, tiny, tiny_catalogs):
    oracle(monkeypatch, tiny, tiny_catalogs, [10])
    r = optimize_dabc(tiny, tiny_catalogs, budget(), config(e_init=3, max_cycles=0), 1)
    assert r.initial_sources == 1 and r.search_counts["evals"] == 3
    assert r.initialization["duplicate_sources"] == 2

"""Discrete ABC: employed -> ranked onlookers -> one scout per stale source."""

from dataclasses import replace
from random import Random
from time import monotonic
import platform
from mhbo_warehouse.errors import ModelError, LimitReached
from mhbo_warehouse.planning.budgets import DecoderLimits
from mhbo_warehouse.planning.context import prepare_context
from mhbo_warehouse.planning.catalogs import verify_catalogs
from mhbo_warehouse.planning.results import Status
from mhbo_warehouse.planning.evaluation import evaluate
from mhbo_warehouse.planning.repair import bounded_repair
from .evaluation_session import EvaluationSession, EvaluationAbort
from .population import deterministic_seeds, random_genotype, better
from .elite import EliteArchive
from .abc_config import ABCConfig
from .abc_colony import FoodSource, choose_source, replace_source
from .abc_operators import neighbor
from .abc_results import ABCResult


def optimize_dabc(
    snapshot, catalogs, budget, config: ABCConfig, seed: int, *, limits=DecoderLimits()
) -> ABCResult:
    """Fixed catalogs; only initialization may repair. All EVAL are globally paid."""
    begin = monotonic()
    archive = EliteArchive()
    session = EvaluationSession(
        snapshot,
        catalogs,
        budget,
        limits,
        archive,
        evaluator=evaluate,
        repairer=bounded_repair,
    )
    sources = []
    events = []
    phases = []
    diagnostics = []
    initialization = {}
    initial = 0
    feasible = None
    reason = "MAX_CYCLES"
    fatal = None
    start_evals = budget.value("evals")
    counts = {
        k: 0
        for k in (
            "cycles_started",
            "cycles_completed",
            "employed_attempts",
            "onlooker_attempts",
            "scout_attempts",
            "source_replacements",
            "strict_improvements",
            "rejected_candidates",
            "no_neighbor",
            "duplicate_sources",
        )
    }

    def local(index, phase, cycle):
        budget.consume(0)
        counts[phase + "_attempts"] += 1
        old = sources[index]
        n = neighbor(old.individual.genotype, catalogs, rng)
        event = dict(
            cycle=cycle,
            phase=phase,
            slot=index,
            old=old.individual.genotype,
            trial_before=old.trial,
            operator=n.operator,
            candidate=n.genotype,
            outcome="INTERRUPTED",
        )
        events.append(event)
        if n.genotype is None:
            sources[index] = replace(old, trial=old.trial + 1)
            counts["no_neighbor"] += 1
            event.update(outcome="NO_NEIGHBOR", trial_after=sources[index].trial)
            return
        try:
            person, result = session.run(n.genotype, phase)
        except (EvaluationAbort, LimitReached):
            sources[index] = replace(old, trial=old.trial + 1)
            event["trial_after"] = sources[index].trial
            raise
        outcome = replace_source(sources, index, person)
        event.update(
            outcome=outcome,
            status=result.status.value,
            trial_after=sources[index].trial,
        )
        if outcome == "IMPROVED":
            counts["source_replacements"] += 1
            counts["strict_improvements"] += 1
        else:
            counts["rejected_candidates"] += 1
            counts["duplicate_sources"] += int(outcome == "DUPLICATE_SOURCE")

    try:
        if type(seed) is not int or not isinstance(config, ABCConfig):
            raise ModelError("ABCConfig and explicit integer seed required")
        config.check_budget(budget)
        with budget.measure("dabc"):
            context = prepare_context(snapshot, budget)
            status = verify_catalogs(context, catalogs, budget)
            if status != Status.VALID:
                raise EvaluationAbort("Snapshot/catalog mismatch", status.value)
            rng = Random(seed)
            if not snapshot.assignments:
                _, feasible = session.run(
                    deterministic_seeds(snapshot, catalogs)[0],
                    "feasibility-only",
                    config.r_max,
                )
                reason = "FEASIBILITY_ONLY"
            else:
                seeds = list(deterministic_seeds(snapshot, catalogs))
                init_start = budget.value("evals")
                log_start = len(session.log)
                try:
                    with (
                        budget.scope(evals=config.e_init),
                        budget.measure("abc_initialization"),
                    ):
                        while (
                            len(sources) < config.n_sources
                            and budget.value("evals") - init_start < config.e_init
                        ):
                            x = (
                                seeds.pop(0)
                                if seeds
                                else random_genotype(catalogs, rng)
                            )
                            person, _ = session.run(x, "initialization", config.r_max)
                            if person is not None:
                                if any(
                                    s.individual.genotype == person.genotype
                                    for s in sources
                                ):
                                    counts["duplicate_sources"] += 1
                                else:
                                    sources.append(FoodSource(person))
                except EvaluationAbort as exc:
                    if exc.reason != "local evals limit":
                        raise
                    diagnostics.append("INITIALIZATION_CAP_REACHED_DURING_REPAIR")
                finally:
                    initial = len(sources)
                    logs = session.log[log_start:]
                    initialization = dict(
                        evals=budget.value("evals") - init_start,
                        sources=initial,
                        valid_evals=sum(e["status"] == "VALID" for e in logs),
                        rejected_evals=sum(e["status"] != "VALID" for e in logs),
                        repeated_genotypes=sum(e["duplicate"] for e in logs),
                        duplicate_sources=counts["duplicate_sources"],
                        remaining_evals=max(
                            0, budget.limits.evals - budget.value("evals")
                        ),
                        remaining_checks=max(0, budget.max_checks - budget.checks),
                        remaining_reservations=max(
                            0, budget.max_reservations - budget.reservations
                        ),
                    )
                if not sources:
                    raise EvaluationAbort("INITIALIZATION_NO_VALID")
                # Stable slot order starts canonical; later replacements keep their slot.
                sources.sort(key=lambda s: s.individual.key)
                for cycle in range(config.max_cycles):
                    budget._check("evals", 1, budget.limits.evals)
                    counts["cycles_started"] += 1
                    trace = dict(
                        cycle=cycle, completed=False, source_count=len(sources)
                    )
                    phases.append(trace)
                    with budget.measure("abc_employed"):
                        for i in range(len(sources)):
                            local(i, "employed", cycle)
                    with budget.measure("abc_onlooker"):
                        for _ in range(config.n_onlookers):
                            budget.consume(0)
                            local(choose_source(sources, rng), "onlooker", cycle)
                    with budget.measure("abc_scout"):
                        for i in range(len(sources)):
                            if sources[i].trial < config.trial_limit:
                                continue
                            budget.consume(0)
                            counts["scout_attempts"] += 1
                            old = sources[i]
                            x = random_genotype(catalogs, rng)
                            event = dict(
                                cycle=cycle,
                                phase="scout",
                                slot=i,
                                old=old.individual.genotype,
                                trial_before=old.trial,
                                candidate=x,
                                outcome="INTERRUPTED",
                            )
                            events.append(event)
                            person, result = session.run(
                                x, "scout"
                            )  # no repair, one attempt
                            outcome = replace_source(sources, i, person, scout=True)
                            event.update(
                                outcome=outcome,
                                status=result.status.value,
                                trial_after=sources[i].trial,
                            )
                            if outcome == "SCOUT_REPLACED":
                                counts["source_replacements"] += 1
                                counts["strict_improvements"] += int(
                                    better(person, old.individual)
                                )
                            else:
                                counts["rejected_candidates"] += 1
                                counts["duplicate_sources"] += int(
                                    outcome == "DUPLICATE_SOURCE"
                                )
                    trace["completed"] = True
                    counts["cycles_completed"] += 1
    except EvaluationAbort as exc:
        reason = exc.reason
        fatal = exc.status
    except LimitReached as exc:
        reason = str(exc)
    except (ModelError, TypeError, AttributeError, StopIteration) as exc:
        reason = str(exc)
        fatal = "INVALID_INPUT"
    counts["evals"] = budget.value("evals") - start_evals
    counts["repeated_genotypes"] = sum(e["duplicate"] for e in session.log)
    counts["invalid_or_cut_evals"] = sum(e["status"] != "VALID" for e in session.log)
    counts["elite_improvements"] = max(0, len(archive.history) - 1)
    for phase in (
        "initialization",
        "employed",
        "onlooker",
        "scout",
        "feasibility-only",
    ):
        counts[phase + "_evals"] = sum(
            e["phase"].split(":")[0] == phase for e in session.log
        )
    status = fatal or (
        "VALID"
        if archive.best is not None
        or (feasible is not None and feasible.status == Status.VALID)
        else "NO_FEASIBLE_CANDIDATE"
    )
    return ABCResult(
        status=status,
        termination_reason=reason,
        seed=seed,
        snapshot_fingerprint=getattr(catalogs, "snapshot_fingerprint", ""),
        catalog_id=getattr(catalogs, "catalog_id", ""),
        config_id=config.config_id if isinstance(config, ABCConfig) else None,
        model_best=archive.best,
        feasibility_result=feasible,
        sources=tuple(sources),
        initial_sources=initial,
        initialization=initialization,
        phases=tuple(phases),
        events=tuple(events),
        evaluations=tuple(session.log),
        elite_history=tuple(
            dict(
                genotype=p.genotype,
                quality=p.quality,
                evaluation_index=p.evaluation_index,
            )
            for p in archive.history
        ),
        search_counts=counts,
        counters=budget.report(),
        elapsed_seconds=monotonic() - begin,
        python_version=platform.python_version(),
        diagnostics=tuple(diagnostics),
    )

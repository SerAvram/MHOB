"""Normative MHBO-W cycle, model-only stage 3C. Every candidate uses shared EVAL."""

from random import Random
import platform
from mhbo_warehouse.domain.snapshots import PlanningSnapshot
from mhbo_warehouse.domain.plans import FleetTemporalPlan
from mhbo_warehouse.planning.catalogs import RouteCatalogs, verify_catalogs
from mhbo_warehouse.planning.context import prepare_context
from mhbo_warehouse.planning.evaluation import evaluate
from mhbo_warehouse.planning.repair import bounded_repair
from mhbo_warehouse.planning.budgets import SearchBudget, DecoderLimits
from mhbo_warehouse.planning.results import Status
from mhbo_warehouse.errors import ModelError, LimitReached
from .config import MHBOConfig
from .population import (
    better,
    unique_individuals,
    select_survivors,
    deterministic_seeds,
    random_genotype,
    project_incumbent,
    reference_time,
)
from .elite import EliteArchive, replace_queen
from .mating_flight import mating_flight
from .crossover import crossover
from .mutation import mutate
from .workers import improve_workers
from .results import OptimizationResult


from .evaluation_session import EvaluationSession, EvaluationAbort as _Abort


class _EvaluationSession(EvaluationSession):
    """Compatibility wrapper preserving the MHBO evaluator injection point."""

    def __init__(self, snapshot, catalogs, budget, limits, archive):
        super().__init__(
            snapshot,
            catalogs,
            budget,
            limits,
            archive,
            evaluator=evaluate,
            repairer=bounded_repair,
        )


def optimize_mhbo_w(
    snapshot: PlanningSnapshot,
    catalogs: RouteCatalogs,
    budget: SearchBudget,
    config: MHBOConfig,
    seed: int,
    *,
    incumbent: FleetTemporalPlan | None = None,
    limits: DecoderLimits = DecoderLimits(),
) -> OptimizationResult:
    """Catalogs are fixed input. No hidden generation, cache, other optimizer or commit."""
    archive = EliteArchive()
    session = _EvaluationSession(snapshot, catalogs, budget, limits, archive)
    population = ()
    initial = 0
    flights = []
    diagnostics = []
    tref = None
    feasible = None
    reason = "GMAX"
    fatal = None
    queen = None
    degenerate = False
    start_evals = budget.value("evals")
    search_counters = (
        "flights",
        "encounters",
        "accepted_drones",
        "broods",
        "mutation_attempts",
        "worker_improvements",
        "queen_replacements",
        "repeated_genotypes",
        "mutation_only",
        "init_evals",
        "refill_evals",
        "worker_evals",
    )
    for key in search_counters:
        budget.counts.setdefault(key, 0)
    try:
        if type(seed) is not int:
            raise ModelError("seed must be an explicit integer")
        if not isinstance(config, MHBOConfig):
            raise ModelError("MHBOConfig required")
        config.check_budget(budget)
        with budget.measure("mhbo"):
            context = prepare_context(snapshot, budget)
            status = verify_catalogs(context, catalogs, budget)
            if status != Status.VALID:
                raise _Abort("Snapshot/catalog mismatch", status.value)
            rng = Random(seed)
            if not snapshot.assignments:
                x = deterministic_seeds(snapshot, catalogs)[0]
                _, feasible = session.run(x, "feasibility-only", config.r_max)
                reason = "FEASIBILITY_ONLY"
            else:
                tref = reference_time(context, catalogs, budget)
                hint, note = project_incumbent(context, catalogs, incumbent)
                diagnostics.append(note)
                seeds = list(deterministic_seeds(snapshot, catalogs))
                if hint is not None:
                    seeds.insert(0, hint)
                init_start = budget.value("evals")
                pool = []
                try:
                    with (
                        budget.scope(evals=config.e_init),
                        budget.measure("initialization"),
                    ):
                        while (
                            len(pool) < config.p_max
                            and budget.value("evals") - init_start < config.e_init
                        ):
                            x = (
                                seeds.pop(0)
                                if seeds
                                else random_genotype(catalogs, rng)
                            )
                            person, _ = session.run(x, "initialization", config.r_max)
                            if person is not None:
                                pool = list(unique_individuals((*pool, person)))
                except _Abort as exc:
                    if exc.reason != "local evals limit":
                        raise
                    diagnostics.append("INITIALIZATION_CAP_REACHED_DURING_REPAIR")
                finally:
                    session.bump("init_evals", budget.value("evals") - init_start)
                    initial = len(pool)
                    population = tuple(pool)
                if not pool:
                    raise _Abort("INITIALIZATION_NO_VALID")
                queen = pool[
                    0
                ]  # initial ties: canonical first, not first randomly discovered
                # Equal archived record stays archived; current queen ties never change.
                degenerate = len(pool) == 1
                diagnostics.append(
                    f"INITIALIZATION_REMAINING_EVALS={max(0, budget.limits.evals - budget.value('evals'))}"
                )
                stall = 0
                for generation in range(config.g_max):
                    budget._check("evals", 1, budget.limits.evals)
                    budget.consume(0)
                    old_queen = queen
                    donors = tuple(
                        x for x in population if x.genotype != queen.genotype
                    )
                    with budget.measure("mating_flight"):
                        flight = mating_flight(queen, donors, tref, config, rng, budget)
                    session.bump("flights")
                    session.bump("encounters", len(flight.encounters))
                    session.bump("accepted_drones", len(flight.sperm))
                    trace = dict(
                        generation=generation,
                        queen_before=queen.genotype,
                        quality_before=queen.quality,
                        initial_speed=flight.initial_speed,
                        encounters=flight.encounters,
                        sperm=tuple(d.genotype for d in flight.sperm),
                        flight_stop=flight.stop_reason,
                        offspring=[],
                        queen_after=None,
                        quality_after=None,
                        population_size=None,
                        completed=False,
                    )
                    flights.append(trace)
                    brood = []
                    if "deadline" in flight.stop_reason:
                        raise _Abort(flight.stop_reason)
                    partners = flight.sperm or (None,)
                    for drone in partners:
                        budget.consume(0)
                        with budget.measure("recombination"):
                            if drone is None:
                                session.bump("mutation_only")
                                mut = mutate(
                                    flight.queen.genotype,
                                    catalogs,
                                    rng,
                                    config.mutation_probability,
                                    force=True,
                                )
                                mask = ()
                                fragment = ()
                                parent = None
                            else:
                                x, mask, fragment = crossover(
                                    flight.queen.genotype, drone.genotype, catalogs, rng
                                )
                                mut = mutate(
                                    x, catalogs, rng, config.mutation_probability
                                )
                                parent = drone.genotype
                            if mut.attempted:
                                session.bump("mutation_attempts")
                        trace["offspring"].append(
                            dict(
                                parent=parent,
                                mask=mask,
                                fragment=fragment,
                                mutation=mut.operator,
                                genotype=mut.genotype,
                            )
                        )
                        if drone is None and not mut.changed:
                            continue
                        session.bump("broods")
                        person, _ = session.run(mut.genotype, "brood", config.r_max)
                        if person is None:
                            continue
                        brood.append(person)  # retain valid pre-worker child, too
                        workers_start = budget.value("evals")
                        try:
                            person = improve_workers(
                                person,
                                catalogs,
                                rng,
                                budget,
                                config.worker_evals,
                                lambda x, family: session.run(x, family, 0)[0],
                                lambda x, family: session.bump("worker_improvements"),
                            )
                        finally:
                            session.bump(
                                "worker_evals", budget.value("evals") - workers_start
                            )
                        brood.append(person)
                    candidate = replace_queen(queen, archive.best)
                    if candidate is not queen:
                        session.bump("queen_replacements")
                    queen = candidate
                    population = select_survivors(
                        queen, (*population, *brood, archive.best), config.p_max, rng
                    )
                    refill_start = budget.value("evals")
                    try:
                        with (
                            budget.scope(evals=config.e_fill),
                            budget.measure("refill"),
                        ):
                            while (
                                len(population) < config.p_max
                                and budget.value("evals") - refill_start < config.e_fill
                            ):
                                person, _ = session.run(
                                    random_genotype(catalogs, rng),
                                    "refill",
                                    config.r_max,
                                )
                                if person is not None:
                                    candidate = replace_queen(queen, person)
                                    if candidate is not queen:
                                        session.bump("queen_replacements")
                                    queen = candidate
                                    population = (
                                        queen,
                                        *tuple(
                                            x
                                            for x in unique_individuals(
                                                (*population, person)
                                            )
                                            if x.genotype != queen.genotype
                                        ),
                                    )
                    except _Abort as exc:
                        if exc.reason != "local evals limit":
                            raise
                        diagnostics.append("REFILL_CAP_REACHED_DURING_REPAIR")
                    finally:
                        session.bump(
                            "refill_evals", budget.value("evals") - refill_start
                        )
                    degenerate = degenerate or len(population) == 1
                    stall = 0 if better(queen, old_queen) else stall + 1
                    trace.update(
                        queen_after=queen.genotype,
                        quality_after=queen.quality,
                        population_size=len(population),
                        completed=True,
                        stall=stall,
                    )
                    if stall >= config.g_stall:
                        reason = "STAGNATION"
                        break
                    if (
                        not flight.sperm
                        and not trace["offspring"][0]["mask"]
                        and trace["offspring"][0]["mutation"]
                        == "NO_APPLICABLE_OPERATOR"
                    ):
                        reason = "NO_APPLICABLE_MUTATION"
                        break
    except _Abort as exc:
        reason = exc.reason
        fatal = exc.status
    except LimitReached as exc:
        reason = str(exc)
    except (ModelError, TypeError, AttributeError, StopIteration) as exc:
        reason = str(exc)
        fatal = "INVALID_INPUT"
    # Interrupted worker/repair cannot erase a completed elite improvement.
    if archive.best is not None and queen is not None and better(archive.best, queen):
        queen = archive.best
        session.bump("queen_replacements")
        population = (
            queen,
            *tuple(x for x in population if x.genotype != queen.genotype),
        )[: config.p_max]
    degenerate = degenerate or initial == 1 or len(population) == 1
    history = tuple(
        dict(
            genotype=x.genotype, quality=x.quality, evaluation_index=x.evaluation_index
        )
        for x in archive.history
    )
    diagnostics.append(
        "RNG=CPython random.Random MT19937; Python=" + platform.python_version()
    )
    budget.counts["mhbo_evals"] = budget.value("evals") - start_evals
    status = fatal or (
        "VALID"
        if archive.best is not None
        or (feasible is not None and feasible.status == Status.VALID)
        else "NO_FEASIBLE_CANDIDATE"
    )
    return OptimizationResult(
        status,
        archive.best,
        feasible,
        reason,
        seed,
        tref,
        tuple(population),
        initial,
        degenerate,
        tuple(flights),
        tuple(session.log),
        history,
        budget.report(),
        tuple(diagnostics),
    )

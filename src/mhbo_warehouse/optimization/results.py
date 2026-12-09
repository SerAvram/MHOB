"""Model optimization result. VALID never denotes DAG acceptance or commit."""

from dataclasses import dataclass, field
from fractions import Fraction
from .population import Individual
from mhbo_warehouse.planning.results import DecodeResult


@dataclass(frozen=True, slots=True)
class OptimizationResult:
    status: str
    model_best: Individual | None
    feasibility_result: DecodeResult | None
    termination_reason: str
    seed: int
    t_ref: Fraction | None
    population: tuple[Individual, ...] = ()
    initial_population_size: int = 0
    degenerate_population: bool = False
    flights: tuple[dict, ...] = ()
    evaluations: tuple[dict, ...] = ()
    elite_history: tuple[dict, ...] = ()
    counters: dict = field(default_factory=dict)
    diagnostics: tuple[str, ...] = ()
    execution_checked: bool = False

    @property
    def plan(self):
        return (
            self.model_best.plan
            if self.model_best
            else (self.feasibility_result.plan if self.feasibility_result else None)
        )

    @property
    def genotype(self):
        return (
            self.model_best.genotype
            if self.model_best
            else (self.feasibility_result.genotype if self.feasibility_result else None)
        )

    def report(self):
        from mhbo_warehouse.io.schemas import encode

        def brief(x):
            return (
                None
                if x is None
                else dict(
                    genotype=encode(x.genotype),
                    j_t=encode(x.j_t),
                    j_l=encode(x.j_l),
                    evaluation_index=x.evaluation_index,
                )
            )

        return dict(
            status=self.status,
            termination_reason=self.termination_reason,
            seed=self.seed,
            t_ref=encode(self.t_ref),
            model_best=brief(self.model_best),
            feasibility_only=self.feasibility_result is not None,
            population=[brief(x) for x in self.population],
            initial_population_size=self.initial_population_size,
            degenerate_population=self.degenerate_population,
            flights=encode(self.flights),
            evaluations=encode(self.evaluations),
            elite_history=encode(self.elite_history),
            counters=self.counters,
            diagnostics=list(self.diagnostics),
            execution_checked=False,
            plan_id=self.plan.plan_id if self.plan else None,
        )

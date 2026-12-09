"""D-ABC result and compact model-only diagnostics."""

from dataclasses import dataclass, field
from mhbo_warehouse.planning.results import DecodeResult
from .population import Individual
from .abc_colony import FoodSource


@dataclass(frozen=True, slots=True)
class ABCResult:
    status: str
    termination_reason: str
    seed: int
    snapshot_fingerprint: str
    catalog_id: str
    config_id: str | None
    model_best: Individual | None
    feasibility_result: DecodeResult | None
    sources: tuple[FoodSource, ...] = ()
    initial_sources: int = 0
    initialization: dict = field(default_factory=dict)
    phases: tuple[dict, ...] = ()
    events: tuple[dict, ...] = ()
    evaluations: tuple[dict, ...] = ()
    elite_history: tuple[dict, ...] = ()
    search_counts: dict = field(default_factory=dict)
    counters: dict = field(default_factory=dict)
    elapsed_seconds: float = 0.0
    python_version: str = ""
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

        def brief(p):
            return (
                None
                if p is None
                else dict(
                    genotype=encode(p.genotype),
                    j_t=encode(p.j_t),
                    j_l=encode(p.j_l),
                    evaluation_index=p.evaluation_index,
                )
            )

        return dict(
            status=self.status,
            termination_reason=self.termination_reason,
            seed=self.seed,
            snapshot_fingerprint=self.snapshot_fingerprint,
            catalog_id=self.catalog_id,
            config_id=self.config_id,
            model_best=brief(self.model_best),
            feasibility_only=self.feasibility_result is not None,
            sources=[dict(**brief(s.individual), trial=s.trial) for s in self.sources],
            initial_sources=self.initial_sources,
            initialization=encode(self.initialization),
            phases=encode(self.phases),
            events=encode(self.events),
            evaluations=encode(self.evaluations),
            elite_history=encode(self.elite_history),
            search_counts=self.search_counts,
            counters=self.counters,
            elapsed_seconds=self.elapsed_seconds,
            python_version=self.python_version,
            diagnostics=list(self.diagnostics),
            execution_checked=False,
            plan_id=self.plan.plan_id if self.plan else None,
        )

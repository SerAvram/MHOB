"""Context-bound evaluated individuals and exact lexicographic selection."""

from dataclasses import dataclass, replace
from fractions import Fraction
from decimal import Decimal
from random import Random
from mhbo_warehouse.domain.plans import Genotype, FleetTemporalPlan, OperationKind
from mhbo_warehouse.planning.results import Status
from mhbo_warehouse.planning.baseline import canonical_genotype
from mhbo_warehouse.errors import ModelError


@dataclass(frozen=True, slots=True)
class Individual:
    genotype: Genotype
    snapshot_fingerprint: str
    catalog_id: str
    plan: FleetTemporalPlan
    j_t: Fraction
    j_l: Decimal
    evaluation_index: int

    @property
    def quality(self):
        return self.j_t, self.j_l

    @property
    def key(self):
        return self.quality + (self.genotype.kappa, self.genotype.pi)

    @classmethod
    def from_result(cls, result, catalogs, evaluation_index):
        if (
            result.status != Status.VALID
            or result.plan is None
            or result.metrics is None
            or result.metrics.mean_flow_seconds is None
        ):
            raise ModelError("Individual requires a complete delivery VALID result")
        check_genotype(result.genotype, catalogs)
        if result.plan.genotype != result.genotype:
            raise ModelError("Plan/genotype mismatch")
        return cls(
            result.genotype,
            catalogs.snapshot_fingerprint,
            catalogs.catalog_id,
            result.plan,
            result.metrics.mean_flow_seconds,
            result.metrics.remaining_distance_m,
            evaluation_index,
        )


def check_genotype(x, catalogs):
    ids = tuple(c.robot_id for c in catalogs.robots)
    if (
        not isinstance(x, Genotype)
        or x.robot_ids != ids
        or len(x.kappa) != len(ids)
        or tuple(sorted(x.pi)) != ids
        or any(
            type(k) is not int or not 1 <= k <= len(c.routes)
            for k, c in zip(x.kappa, catalogs.robots)
        )
    ):
        raise ModelError("Structurally invalid genotype")


def better(a, b):
    if (a.snapshot_fingerprint, a.catalog_id) != (b.snapshot_fingerprint, b.catalog_id):
        raise ModelError("Cannot compare individuals from different contexts")
    return a.quality < b.quality


def shuffled(items, rng: Random):
    """Explicit Fisher–Yates; input is always canonically ordered."""
    values = list(items)
    for i in range(len(values) - 1, 0, -1):
        j = rng.randrange(i + 1)
        values[i], values[j] = values[j], values[i]
    return values


def random_genotype(catalogs, rng):
    ids = tuple(c.robot_id for c in catalogs.robots)
    ks = tuple(rng.randrange(1, len(c.routes) + 1) for c in catalogs.robots)
    return Genotype(ids, ks, tuple(shuffled(ids, rng)))


def deterministic_seeds(snapshot, catalogs):
    x = canonical_genotype(snapshot, catalogs)
    duration = {
        c.robot_id: c.routes[k - 1].free_ticks for c, k in zip(catalogs.robots, x.kappa)
    }
    return (
        replace(x, pi=x.robot_ids),
        x,
        replace(x, pi=tuple(sorted(x.robot_ids, key=lambda i: (-duration[i], i)))),
    )


def project_incumbent(context, catalogs, incumbent):
    """Warm hint only: use physical remaining edge sequence, never old times/fitness."""
    if incumbent is None:
        return None, "NO_INCUMBENT"
    if not isinstance(incumbent, FleetTemporalPlan) or incumbent.genotype is None:
        return None, "MISSING_ROUTE_OR_ORDER_METADATA"
    old_ids = [p.robot_id for p in incumbent.robots]
    if len(old_ids) != len(set(old_ids)) or len(set(incumbent.genotype.pi)) != len(
        incumbent.genotype.pi
    ):
        return None, "AMBIGUOUS_INCUMBENT_IDS"
    base = canonical_genotype(context.snapshot, catalogs)
    ks = []
    substitutions = []
    for c, k in zip(catalogs.robots, base.kappa):
        start = context.start(c.robot_id).state.tick
        old = next((p for p in incumbent.robots if p.robot_id == c.robot_id), None)
        edges = (
            None
            if old is None
            else tuple(
                o.edge_id
                for o in old.operations
                if o.kind == OperationKind.MOVE and o.start >= start
            )
        )
        match = next((j + 1 for j, r in enumerate(c.routes) if r.edges == edges), None)
        ks.append(match or k)
        if match is None:
            substitutions.append(c.robot_id)
    pi = tuple(i for i in incumbent.genotype.pi if i in base.robot_ids)
    pi += tuple(i for i in base.robot_ids if i not in pi)
    return Genotype(base.robot_ids, tuple(ks), pi), "PROJECTED" + (
        ":SHORTEST_FALLBACK=" + ",".join(substitutions) if substitutions else ""
    )


def reference_time(context, catalogs, budget):
    """Equation 2.39, seconds: elapsed + locked + shortest free path to delivery."""
    s = context.snapshot
    if not s.assignments:
        raise ModelError("Tref undefined without active deliveries")
    flows = []
    tasks = {q.id: q for q in s.tasks}
    for a in s.assignments:
        budget.consume()
        st = context.start(a.robot_id)
        q = tasks[a.task_id]
        if st.delivery_tick is not None:
            delivery = st.delivery_tick
        else:
            candidates = []
            for route in catalogs.for_robot(a.robot_id):
                tick = st.state.tick
                found = False
                for step in route.steps:
                    budget.consume()
                    for kind, duration in step.services:
                        tick += duration
                        if kind == OperationKind.DELIVERY.value:
                            candidates.append(tick)
                            found = True
                            break
                    if found:
                        break
                    tick += step.turn_ticks + step.travel_ticks
            if not candidates:
                raise ModelError("No free delivery in catalog or locked prefix")
            delivery = min(candidates)
        flows.append(delivery - q.release_tick)
    quantum = Fraction(s.timebase.quantum_s)
    return max(quantum, Fraction(sum(flows), len(flows)) * quantum)


def unique_individuals(items):
    pool = {}
    context = None
    for x in items:
        key = (x.snapshot_fingerprint, x.catalog_id)
        if context is None:
            context = key
        if context != key:
            raise ModelError("Mixed population context")
        old = pool.get(x.genotype)
        if old is None or better(x, old):
            pool[x.genotype] = x
    return tuple(sorted(pool.values(), key=lambda x: x.key))


def select_survivors(queen, items, p_max, rng):
    rest = [
        x for x in unique_individuals((queen, *items)) if x.genotype != queen.genotype
    ]
    best_count = min(len(rest), p_max // 2)  # ceil((Pmax - 1)/2)
    best = rest[:best_count]
    random_part = shuffled(rest[best_count:], rng)[: max(0, p_max - 1 - best_count)]
    return (queen, *sorted(best + random_part, key=lambda x: x.key))

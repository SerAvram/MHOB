"""B: shortest route, release-time/ID priority, D0, bounded repair."""

from mhbo_warehouse.domain.plans import Genotype
from .catalogs import generate_catalogs
from .evaluation import evaluate
from .repair import bounded_repair
from .budgets import DecoderLimits
from .results import DecodeResult, Status


def canonical_genotype(snapshot, catalogs):
    ids = tuple(c.robot_id for c in catalogs.robots)
    ks = tuple(
        min(range(1, len(c.routes) + 1), key=lambda k: (c.routes[k - 1].length, k))
        for c in catalogs.robots
    )
    tasks = {q.id: q for q in snapshot.tasks}
    robots = {r.id: r for r in snapshot.robots}
    active = {a.robot_id for a in snapshot.assignments}

    def priority(rid):
        return (
            (0, tasks[robots[rid].task_id].release_tick, rid)
            if rid in active
            else (1, 0, rid)
        )

    pi = tuple(sorted(ids, key=priority)) if snapshot.assignments else ids
    return Genotype(ids, ks, pi)


def plan_baseline(snapshot, budget, k_max=8, r_max=8, limits=DecoderLimits()):
    result = generate_catalogs(snapshot, budget, k_max)
    if result.status != Status.VALID:
        return DecodeResult(result.status, issues=result.issues), None
    catalogs = result.catalogs
    x = canonical_genotype(snapshot, catalogs)
    decoded = evaluate(snapshot, catalogs, x, budget, limits)
    return bounded_repair(
        snapshot, catalogs, x, decoded, budget, r_max, limits
    ), catalogs

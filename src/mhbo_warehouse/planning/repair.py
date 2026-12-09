"""Nonrecursive one-change repair from the ORIGINAL genotype, first success."""

from dataclasses import replace
from mhbo_warehouse.errors import ModelError, LimitReached
from .evaluation import evaluate
from .budgets import DecoderLimits
from .results import DecodeResult, Status, issue


def repair_neighbors(catalogs, original, failure):
    if failure.failed_robot not in original.robot_ids:
        return
    i = original.robot_ids.index(failure.failed_robot)
    for k in range(1, len(catalogs.for_robot(failure.failed_robot)) + 1):
        if k != original.kappa[i]:
            ks = list(original.kappa)
            ks[i] = k
            yield replace(original, kappa=tuple(ks))
    # The normative 2V contract moves the BLOCKING robot, not an external object.
    rid = failure.blocker
    if rid in original.pi:
        rest = [x for x in original.pi if x != rid]
        for pos in range(len(original.pi)):
            pi = tuple(rest[:pos] + [rid] + rest[pos:])
            if pi != original.pi:
                yield replace(original, pi=pi)


def bounded_repair(
    snapshot,
    catalogs,
    original,
    failure,
    budget,
    r_max=8,
    limits=DecoderLimits(),
    *,
    on_evaluation=None,
):
    if type(r_max) is not int or r_max < 0:
        raise ModelError("r_max must be nonnegative")
    if failure.status != Status.INFEASIBLE or not any(
        i.code == "RESOURCE_BLOCKED" for i in failure.issues
    ):
        return failure
    seen = {original}
    tried = 0
    last = failure
    for candidate in repair_neighbors(catalogs, original, failure):
        if tried >= r_max:
            break
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            # A repair is not started unless an EVAL credit is also available.
            budget._check("evals", 1, budget.limits.evals)
            budget.charge("repairs")
        except LimitReached as exc:
            return DecodeResult(Status.LIMIT, issues=issue(str(exc), "SEARCH_LIMIT"))
        tried += 1
        before = budget.value("evals")
        last = evaluate(snapshot, catalogs, candidate, budget, limits)
        if on_evaluation is not None and budget.value("evals") > before:
            on_evaluation(candidate, last)
        if last.status not in (Status.INFEASIBLE, Status.HORIZON):
            return last
    return last

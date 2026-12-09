"""Wroute/Worder: shuffled canonical neighborhoods, strict first improvement."""

from dataclasses import replace
from .population import shuffled, better
from .mutation import insert


def route_neighbors(x, catalogs):
    for i, c in enumerate(catalogs.robots):
        for k in range(1, len(c.routes) + 1):
            if k != x.kappa[i]:
                ks = list(x.kappa)
                ks[i] = k
                yield replace(x, kappa=tuple(ks))


def order_neighbors(x):
    seen = set()
    for p in range(len(x.pi)):
        for q in range(len(x.pi)):
            if p == q:
                continue
            y = replace(x, pi=insert(x.pi, p, q))
            if y not in seen:
                seen.add(y)
                yield y


def improve_workers(
    start, catalogs, rng, budget, limit, evaluate_neighbor, on_improvement=None
):
    """evaluate_neighbor always uses EVAL, offers VALID immediately, and never repairs."""
    current = start
    first = budget.value("evals")
    with budget.scope(evals=limit), budget.measure("workers"):
        while budget.value("evals") - first < limit:
            budget.consume(0)
            improved = False
            families = shuffled(("Wroute", "Worder"), rng)
            seen = set()
            for family in families:
                neighbors = list(
                    route_neighbors(current.genotype, catalogs)
                    if family == "Wroute"
                    else order_neighbors(current.genotype)
                )
                for x in shuffled(neighbors, rng):
                    budget.consume(0)
                    if x in seen:
                        continue
                    seen.add(x)
                    if budget.value("evals") - first >= limit:
                        return current
                    candidate = evaluate_neighbor(x, family)
                    if candidate is not None and better(candidate, current):
                        current = candidate
                        improved = True
                        if on_improvement:
                            on_improvement(current, family)
                        break
                if improved:
                    break
            if not improved:
                break
    return current

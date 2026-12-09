"""One discrete ABC neighbor. No mating, crossover, probability gate or worker search."""

from dataclasses import dataclass, replace
from random import Random
from mhbo_warehouse.domain.plans import Genotype
from .population import check_genotype


@dataclass(frozen=True, slots=True)
class NeighborResult:
    genotype: Genotype | None
    operator: str


def neighbor(x: Genotype, catalogs, rng: Random) -> NeighborResult:
    check_genotype(x, catalogs)
    routes = [i for i, c in enumerate(catalogs.robots) if len(c.routes) > 1]
    families = (["route"] if routes else []) + (["order"] if len(x.pi) > 1 else [])
    if not families:
        return NeighborResult(None, "NO_NEIGHBOR")
    family = (
        families[rng.randrange(len(families))] if len(families) > 1 else families[0]
    )
    if family == "route":
        i = routes[rng.randrange(len(routes))]
        choices = [
            k for k in range(1, len(catalogs.robots[i].routes) + 1) if k != x.kappa[i]
        ]
        ks = list(x.kappa)
        ks[i] = choices[rng.randrange(len(choices))]
        y = replace(x, kappa=tuple(ks))
        op = "route"
    else:
        op = ("swap", "insert")[rng.randrange(2)]
        p = rng.randrange(len(x.pi))
        q = rng.randrange(len(x.pi) - 1)
        if q >= p:
            q += 1
        pi = list(x.pi)
        if op == "swap":
            pi[p], pi[q] = pi[q], pi[p]
        else:
            pi.insert(q, pi.pop(p))
        y = replace(x, pi=tuple(pi))
    check_genotype(y, catalogs)
    return NeighborResult(y, op)

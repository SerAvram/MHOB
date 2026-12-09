"""One route or order mutation, with explicit forced mutation-only fallback."""

from mhbo_warehouse.domain.plans import Genotype
from dataclasses import dataclass, replace
from .population import check_genotype
from mhbo_warehouse.errors import ModelError


@dataclass(frozen=True, slots=True)
class MutationResult:
    genotype: Genotype
    attempted: bool
    changed: bool
    operator: str


def insert(pi, p, q):
    values = list(pi)
    value = values.pop(p)
    values.insert(q, value)
    return tuple(values)


def mutate(x, catalogs, rng, probability, *, force=False):
    check_genotype(x, catalogs)
    if not 0 <= probability <= 1:
        raise ModelError("Invalid mutation probability")
    if not force and rng.random() >= probability:
        return MutationResult(x, False, False, "PROBABILITY_SKIP")
    routes = [i for i, c in enumerate(catalogs.robots) if len(c.routes) > 1]
    families = (["route"] if routes else []) + (["order"] if len(x.pi) > 1 else [])
    if not families:
        return MutationResult(x, True, False, "NO_APPLICABLE_OPERATOR")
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
        child = replace(x, kappa=tuple(ks))
        operator = "route"
    else:
        operator = ("insert", "swap")[rng.randrange(2)]
        p = rng.randrange(len(x.pi))
        q = rng.randrange(len(x.pi) - 1)
        if q >= p:
            q += 1
        if operator == "insert":
            pi = insert(x.pi, p, q)
        else:
            values = list(x.pi)
            values[p], values[q] = values[q], values[p]
            pi = tuple(values)
        child = replace(x, pi=pi)
    check_genotype(child, catalogs)
    return MutationResult(child, True, child != x, operator)

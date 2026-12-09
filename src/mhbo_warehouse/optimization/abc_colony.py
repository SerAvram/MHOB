"""Unique sources, exact rank probabilities, and one-attempt replacement rules."""

from dataclasses import dataclass, replace
from fractions import Fraction
from random import Random
from mhbo_warehouse.errors import ModelError
from .population import Individual, better


@dataclass(frozen=True, slots=True)
class FoodSource:
    individual: Individual
    trial: int = 0

    def __post_init__(self):
        if (
            not isinstance(self.individual, Individual)
            or type(self.trial) is not int
            or self.trial < 0
        ):
            raise ModelError(
                "Source requires an evaluated Individual and nonnegative trial"
            )


def check_colony(sources):
    if not sources:
        return
    first = sources[0].individual
    seen = set()
    for source in sources:
        p = source.individual
        if (p.catalog_id, p.snapshot_fingerprint) != (
            first.catalog_id,
            first.snapshot_fingerprint,
        ):
            raise ModelError("Mixed source contexts")
        if p.genotype in seen:
            raise ModelError("Duplicate active source")
        seen.add(p.genotype)


def rank_probabilities(sources):
    check_colony(sources)
    order = sorted(range(len(sources)), key=lambda i: sources[i].individual.key)
    weights = [Fraction(1, r) for r in range(1, len(order) + 1)]
    total = sum(weights, Fraction())
    return tuple((i, w / total) for i, w in zip(order, weights))


def choose_source(sources, rng: Random):
    ranked = rank_probabilities(sources)
    if not ranked:
        raise ModelError("Cannot select from empty colony")
    # Compare the exact binary rational RNG draw with exact cumulative ranks.
    u = Fraction.from_float(rng.random())
    cumulative = Fraction()
    for i, p in ranked:
        cumulative += p
        if u < cumulative:
            return i
    return ranked[-1][0]


def replace_source(sources, index, candidate, *, scout=False):
    """Mutate one list slot only. Caller already offered every VALID to elite."""
    old = sources[index]
    if candidate is not None:
        better(candidate, old.individual)  # assert context even for a worse scout
        duplicate = any(
            s.individual.genotype == candidate.genotype
            for j, s in enumerate(sources)
            if j != index
        )
        same = candidate.genotype == old.individual.genotype
        if (
            not duplicate
            and not (scout and same)
            and (scout or better(candidate, old.individual))
        ):
            sources[index] = FoodSource(candidate)
            return "SCOUT_REPLACED" if scout else "IMPROVED"
        reason = "DUPLICATE_SOURCE" if duplicate or (scout and same) else "NOT_IMPROVED"
    else:
        reason = "INVALID_CANDIDATE"
    # Scout is a restart attempt, not a failed local improvement; retain trial.
    sources[index] = old if scout else replace(old, trial=old.trial + 1)
    return reason

"""Uniform route mask plus non-cyclic left-to-right order-preserving crossover."""

from dataclasses import replace
from mhbo_warehouse.errors import ModelError
from .population import check_genotype


def recombine(queen, drone, catalogs, mask, a, b):
    check_genotype(queen, catalogs)
    check_genotype(drone, catalogs)
    n = len(queen.robot_ids)
    if (
        len(mask) != n
        or any(type(v) is not int or v not in (0, 1) for v in mask)
        or type(a) is not int
        or type(b) is not int
        or not 0 <= a <= b < n
    ):
        raise ModelError("Invalid mask or inclusive zero-based fragment")
    ks = tuple(q if m else d for q, d, m in zip(queen.kappa, drone.kappa, mask))
    segment = queen.pi[a : b + 1]
    occupied = set(segment)
    rest = iter(i for i in drone.pi if i not in occupied)
    pi = tuple(queen.pi[i] if a <= i <= b else next(rest) for i in range(n))
    child = replace(queen, kappa=ks, pi=pi)
    check_genotype(child, catalogs)
    return child


def crossover(queen, drone, catalogs, rng):
    n = len(queen.robot_ids)
    if n == 0:
        raise ModelError("No genes to cross")
    mask = tuple(rng.randrange(2) for _ in range(n))
    # One uniform rank over ALL n(n+1)/2 inclusive fragments, not biased endpoints.
    rank = rng.randrange(n * (n + 1) // 2)
    a = 0
    while rank >= n - a:
        rank -= n - a
        a += 1
    b = a + rank
    return recombine(queen, drone, catalogs, mask, a, b), mask, (a, b)

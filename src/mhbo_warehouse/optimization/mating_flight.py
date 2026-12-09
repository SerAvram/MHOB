"""Actual mating: frozen queen, shuffled drones, finite speed/energy, accepted sperm."""

from mhbo_warehouse.domain.plans import Genotype
from dataclasses import dataclass
from decimal import Decimal
from math import exp, isfinite
from mhbo_warehouse.errors import ModelError, LimitReached
from .population import Individual, shuffled, better


@dataclass(frozen=True, slots=True)
class Encounter:
    drone: Genotype
    f_queen: float
    f_drone: float
    speed: float
    energy: float
    probability: float
    uniform: float
    accepted: bool
    next_speed: float
    next_energy: float


@dataclass(frozen=True, slots=True)
class FlightResult:
    queen: Individual
    sperm: tuple[Individual, ...]
    encounters: tuple[Encounter, ...]
    initial_speed: float
    stop_reason: str


def mating_probability(fq, fd, speed):
    if any(not isfinite(float(v)) for v in (fq, fd, speed)) or speed <= 0:
        raise ModelError("Mating inputs must be finite, speed positive")
    return exp(-abs(float(fd) - float(fq)) / speed)


def mating_flight(queen, drones, t_ref, config, rng, budget):
    if t_ref <= 0:
        raise ModelError("Tref must be positive")
    if len({d.genotype for d in drones}) != len(drones) or any(
        d.genotype == queen.genotype for d in drones
    ):
        raise ModelError("Drone pool must be distinct and exclude queen")
    for d in drones:
        better(d, queen)  # verifies context
    speed = rng.uniform(config.s_lo, config.s_hi)
    initial = speed
    energy = Decimal(str(config.energy))
    decrement = Decimal(str(config.energy_step))
    sperm = []
    encounters = []
    ordered = shuffled(sorted(drones, key=lambda d: d.key), rng)
    reason = "DRONES_EXHAUSTED"
    for drone in ordered:
        try:
            budget.consume(0)
        except LimitReached as exc:
            reason = str(exc)
            break
        if energy <= 0:
            reason = "ENERGY_EXHAUSTED"
            break
        if speed <= config.s_min:
            reason = "SPEED_THRESHOLD"
            break
        if len(sperm) >= config.s_max:
            reason = "SPERMATHECA_FULL"
            break
        fq = float(queen.j_t / t_ref)
        fd = float(drone.j_t / t_ref)
        p = mating_probability(fq, fd, speed)
        u = rng.random()
        accepted = u < p
        next_speed = config.alpha_m * speed
        next_energy = energy - decrement
        encounters.append(
            Encounter(
                drone.genotype,
                fq,
                fd,
                speed,
                float(energy),
                p,
                u,
                accepted,
                next_speed,
                float(next_energy),
            )
        )
        if accepted:
            sperm.append(drone)
        speed = next_speed
        energy = next_energy
    return FlightResult(queen, tuple(sperm), tuple(encounters), initial, reason)

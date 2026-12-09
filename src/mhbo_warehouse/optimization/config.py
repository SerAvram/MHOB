"""Explicit algorithm parameters; demonstration values live in example JSON only."""

from dataclasses import dataclass
import json
from math import isfinite
from pathlib import Path
from mhbo_warehouse.errors import ModelError


@dataclass(frozen=True, slots=True)
class MHBOConfig:
    p_max: int
    e_init: int
    e_fill: int
    g_max: int
    g_stall: int
    s_max: int
    s_min: float
    s_lo: float
    s_hi: float
    alpha_m: float
    energy: float
    energy_step: float
    mutation_probability: float
    worker_evals: int
    r_max: int
    boundary_test: bool = False

    def __post_init__(self):
        for name in (
            "p_max",
            "g_stall",
            "s_max",
            "e_init",
            "e_fill",
            "g_max",
            "worker_evals",
            "r_max",
        ):
            v = getattr(self, name)
            lower = 1 if name in ("p_max", "g_stall", "s_max") else 0
            if type(v) is not int or v < lower:
                raise ModelError(f"{name} must be an integer >= {lower}")
        for name in (
            "s_min",
            "s_lo",
            "s_hi",
            "alpha_m",
            "energy",
            "energy_step",
            "mutation_probability",
        ):
            v = getattr(self, name)
            if type(v) not in (int, float) or not isfinite(v):
                raise ModelError(f"{name} must be finite")
        if not 0 < self.s_min < self.s_lo <= self.s_hi:
            raise ModelError("Require 0 < s_min < s_lo <= s_hi")
        if not 0 < self.alpha_m < 1 or self.energy <= 0 or self.energy_step <= 0:
            raise ModelError("Invalid speed decay or energy")
        if (
            not 0 <= self.mutation_probability <= 1
            or type(self.boundary_test) is not bool
        ):
            raise ModelError("Invalid mutation probability or boundary_test")

    def check_budget(self, budget):
        if not self.boundary_test and (
            budget.limits.evals < 4 * self.p_max or 2 * self.e_init > budget.limits.evals
        ):
            raise ModelError(
                "Standard configuration requires Emax >= 4*Pmax and 2*Einit <= Emax; boundary_test is for limit tests"
            )


def load_config(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ModelError("Configuration must be an object")
        return MHBOConfig(**data)
    except (TypeError, ValueError) as exc:
        raise ModelError(f"Invalid MHBO configuration: {exc}") from exc

"""Explicit D-ABC parameters; computational caps belong to SearchBudget."""

from dataclasses import dataclass, asdict
from hashlib import sha256
import json
from pathlib import Path
from mhbo_warehouse.errors import ModelError


@dataclass(frozen=True, slots=True)
class ABCConfig:
    n_sources: int
    n_onlookers: int
    trial_limit: int
    max_cycles: int
    e_init: int
    r_max: int
    boundary_test: bool = False

    def __post_init__(self):
        for name in (
            "n_sources",
            "n_onlookers",
            "trial_limit",
            "max_cycles",
            "e_init",
            "r_max",
        ):
            lower = 1 if name in ("n_sources", "trial_limit") else 0
            if type(getattr(self, name)) is not int or getattr(self, name) < lower:
                raise ModelError(f"{name} must be an integer >= {lower}")
        if type(self.boundary_test) is not bool:
            raise ModelError("boundary_test must be bool")

    def check_budget(self, budget):
        if not self.boundary_test and (
            budget.limits.evals < 4 * self.n_sources
            or 2 * self.e_init > budget.limits.evals
        ):
            raise ModelError(
                "Standard configuration requires Emax >= 4*Ns and 2*Einit <= Emax; boundary_test is for limit tests"
            )

    @property
    def config_id(self):
        return sha256(
            json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


def load_abc_config(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ModelError("Configuration must be an object")
        return ABCConfig(**data)
    except (TypeError, ValueError) as exc:
        raise ModelError(f"Invalid ABC configuration: {exc}") from exc

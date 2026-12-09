"""Model-only single-record archive, independent of the flight queen."""

from dataclasses import dataclass, field
from .population import Individual, better


@dataclass(slots=True)
class EliteArchive:
    best: Individual | None = None
    history: list[Individual] = field(default_factory=list)

    def offer(self, candidate: Individual) -> bool:
        if self.best is None or better(candidate, self.best):
            self.best = candidate
            self.history.append(candidate)
            return True
        return False


def replace_queen(queen: Individual, candidate: Individual) -> Individual:
    return candidate if better(candidate, queen) else queen

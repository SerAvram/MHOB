from mhbo_warehouse.domain.immutable import ImmutableRecord
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class OperationKind(StrEnum):
    MOVE = "move"
    TURN = "turn"
    WAIT = "wait"
    PICKUP = "pickup"
    DELIVERY = "delivery"
    PARK = "park"


@dataclass(frozen=True, slots=True)
class ResourceOperation(ImmutableRecord):
    """Physical operation only: resource claims/VALID flags are not trusted inputs."""

    id: str
    kind: OperationKind
    start: int
    end: int | None
    vertex: str | None = None
    edge_id: str | None = None
    task_id: str | None = None
    target_orientation: Decimal | None = None


@dataclass(frozen=True, slots=True)
class RobotTemporalPlan(ImmutableRecord):
    robot_id: str
    operations: tuple[ResourceOperation, ...]


@dataclass(frozen=True, slots=True)
class Genotype(ImmutableRecord):
    robot_ids: tuple[str, ...]
    kappa: tuple[int, ...]
    pi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FleetTemporalPlan(ImmutableRecord):
    snapshot_id: str
    context_version: int
    plan_id: str
    robots: tuple[RobotTemporalPlan, ...]
    genotype: Genotype | None = None  # metadata only; no decoder or route catalogs yet

from mhbo_warehouse.domain.immutable import ImmutableRecord
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class RobotMode(StrEnum):
    STOPPED = "stopped"
    MOVING = "moving"
    TURNING = "turning"
    SERVICE = "service"


class TaskPhase(StrEnum):
    IDLE = "idle"
    PICKUP = "awaiting_pickup"
    LOADED = "loaded"
    DELIVERED = "delivered"


@dataclass(frozen=True, slots=True)
class RobotSpecification(ImmutableRecord):
    id: str
    length: Decimal
    width: Decimal
    max_speed: Decimal
    acceleration: Decimal
    braking_limit: Decimal
    angular_speed: Decimal
    angular_acceleration: Decimal
    payload_capacity: Decimal


@dataclass(frozen=True, slots=True)
class BoundaryState(ImmutableRecord):
    """Trusted state at the beginning of a locked prefix, always at rest."""

    tick: int
    vertex: str
    orientation: Decimal
    phase: TaskPhase
    task_id: str | None = None
    load: Decimal = Decimal(0)
    service_kind: str | None = None
    service_remaining_ticks: int = 0


@dataclass(frozen=True, slots=True)
class RobotState(ImmutableRecord):
    id: str
    specification_id: str
    parking: str
    vertex: str | None
    orientation: Decimal
    phase: TaskPhase = TaskPhase.IDLE
    task_id: str | None = None
    load: Decimal = Decimal(0)
    plan_version: int = 0
    edge_id: str | None = None
    edge_distance: Decimal = Decimal(0)
    speed: Decimal = Decimal(0)
    angular_speed: Decimal = Decimal(0)
    mode: RobotMode = RobotMode.STOPPED
    service_kind: str | None = None
    service_remaining_ticks: int = 0

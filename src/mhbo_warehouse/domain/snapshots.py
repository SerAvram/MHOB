from mhbo_warehouse.domain.immutable import ImmutableRecord
from dataclasses import dataclass
from .graph import WarehouseGraph
from .robots import RobotSpecification, RobotState, BoundaryState
from .tasks import TransportTask
from .plans import ResourceOperation
from mhbo_warehouse.motion.timebase import TimeBase
from mhbo_warehouse.resources.model import WarehouseResourceMap
from mhbo_warehouse.resources.reservations import ResourceReservation


@dataclass(frozen=True, slots=True)
class Assignment(ImmutableRecord):
    task_id: str
    robot_id: str


@dataclass(frozen=True, slots=True)
class LockedPrefix(ImmutableRecord):
    robot_id: str
    anchor: BoundaryState
    operations: tuple[ResourceOperation, ...]


@dataclass(frozen=True, slots=True)
class PlanningSnapshot(ImmutableRecord):
    id: str
    context_version: int
    catalog_version: str
    assignment_version: int
    locked_version: int
    timebase: TimeBase
    now: int
    horizon: int  # absolute TH, in ticks
    known_from: int
    known_until: int
    graph: WarehouseGraph
    resource_map: WarehouseResourceMap
    specifications: tuple[RobotSpecification, ...]
    robots: tuple[RobotState, ...]
    tasks: tuple[TransportTask, ...]
    assignments: tuple[Assignment, ...]
    locked_prefixes: tuple[LockedPrefix, ...] = ()
    external_reservations: tuple[ResourceReservation, ...] = ()

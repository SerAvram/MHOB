from mhbo_warehouse.domain.immutable import ImmutableRecord
from dataclasses import dataclass
from .intervals import TimeInterval


@dataclass(frozen=True, slots=True)
class ResourceReservation(ImmutableRecord):
    resource_id: str
    owner: str
    operation_id: str
    maneuver: str
    nominal: TimeInterval
    guard_ticks: int = 0

    @property
    def protected(self) -> TimeInterval:
        """Derive once from nominal; never expand an already protected interval."""
        return self.nominal.protected(self.guard_ticks)


@dataclass(frozen=True, slots=True)
class ReservationTable(ImmutableRecord):
    reservations: tuple[ResourceReservation, ...] = ()

    def add(self, *entries: ResourceReservation) -> "ReservationTable":
        return ReservationTable(self.reservations + tuple(entries))

    def for_resource(self, resource_id: str) -> tuple[ResourceReservation, ...]:
        return tuple(x for x in self.reservations if x.resource_id == resource_id)

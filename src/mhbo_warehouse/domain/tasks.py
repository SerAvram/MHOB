from mhbo_warehouse.domain.immutable import ImmutableRecord
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class TransportTask(ImmutableRecord):
    id: str
    pickup: str
    delivery: str
    release_tick: int
    pickup_seconds: Decimal
    delivery_seconds: Decimal
    mass: Decimal

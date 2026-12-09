from mhbo_warehouse.domain.immutable import ImmutableRecord
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class Resource(ImmutableRecord):
    id: str
    capacity: int
    guard_ticks: int = 0


@dataclass(frozen=True, slots=True)
class ResourceBinding(ImmutableRecord):
    object_id: str
    resources: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CriticalZone(ImmutableRecord):
    id: str
    edges: tuple[str, ...]
    interior_vertices: tuple[str, ...]
    upstream_holding: tuple[str, ...]
    exit_buffers: tuple[str, ...]
    resource_id: str


@dataclass(frozen=True, slots=True)
class WarehouseResourceMap(ImmutableRecord):
    resources: tuple[Resource, ...]
    vertex_bindings: tuple[ResourceBinding, ...]
    edge_bindings: tuple[ResourceBinding, ...]
    holding: tuple[str, ...]
    zones: tuple[CriticalZone, ...]
    incompatible: tuple[tuple[str, str], ...]
    clearance: Decimal
    geometry_evidence: str  # provenance, not a mathematical safety certificate
    version: str

    def for_vertex(self, vertex: str) -> tuple[str, ...]:
        return next(x.resources for x in self.vertex_bindings if x.object_id == vertex)

    def for_edge(self, edge_id: str) -> tuple[str, ...]:
        return next(x.resources for x in self.edge_bindings if x.object_id == edge_id)

    def resource(self, resource_id: str) -> Resource:
        return next(x for x in self.resources if x.id == resource_id)

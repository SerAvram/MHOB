from mhbo_warehouse.domain.immutable import ImmutableRecord
from dataclasses import dataclass
from decimal import Decimal
from math import atan2


@dataclass(frozen=True, slots=True)
class Vertex(ImmutableRecord):
    id: str
    x: Decimal
    y: Decimal
    free_radius: Decimal
    allowed_orientations: tuple[
        Decimal, ...
    ] = ()  # empty: any orientation within the verified disc


@dataclass(frozen=True, slots=True)
class Edge(ImmutableRecord):
    id: str
    source: str
    target: str
    length: Decimal
    width: Decimal
    speed_limit: Decimal


@dataclass(frozen=True, slots=True)
class WarehouseGraph(ImmutableRecord):
    vertices: tuple[Vertex, ...]
    edges: tuple[Edge, ...]

    def vertex(self, node_id: str) -> Vertex:
        return next(v for v in self.vertices if v.id == node_id)

    def edge(self, edge_id: str) -> Edge:
        return next(e for e in self.edges if e.id == edge_id)

    def heading(self, edge: Edge) -> Decimal:
        a, b = self.vertex(edge.source), self.vertex(edge.target)
        return Decimal(str(atan2(float(b.y - a.y), float(b.x - a.x))))

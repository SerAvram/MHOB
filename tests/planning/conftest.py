from dataclasses import replace
from decimal import Decimal as D
import pytest
from mhbo_warehouse.domain.graph import WarehouseGraph, Vertex, Edge
from mhbo_warehouse.domain.robots import TaskPhase, RobotMode
from mhbo_warehouse.resources.model import (
    WarehouseResourceMap,
    Resource,
    ResourceBinding,
    CriticalZone,
)
from mhbo_warehouse.motion.timebase import TimeBase


def scenario(example, points, edges, starts, parks, holding=None, zones=()):
    s, _ = example
    vertices = tuple(
        Vertex(k, D(str(x)), D(str(y)), D(".4")) for k, (x, y) in points.items()
    )
    es = []
    for a, b in edges:
        av = next(v for v in vertices if v.id == a)
        bv = next(v for v in vertices if v.id == b)
        length = ((bv.x - av.x) ** 2 + (bv.y - av.y) ** 2).sqrt()
        es.append(Edge(a + b, a, b, length, D(1), D(1)))
    graph = WarehouseGraph(vertices, tuple(es))
    resources = (
        tuple(Resource(v.id, 1) for v in vertices)
        + tuple(Resource(e.id, 1) for e in es)
        + tuple(Resource(z.resource_id, 1) for z in zones)
    )
    resource_map = WarehouseResourceMap(
        resources,
        tuple(ResourceBinding(v.id, (v.id,)) for v in vertices),
        tuple(
            ResourceBinding(
                e.id, (e.id,) + tuple(z.resource_id for z in zones if e.id in z.edges)
            )
            for e in es
        ),
        tuple(points) if holding is None else tuple(holding),
        tuple(zones),
        (),
        D(".05"),
        "manually verified test graph",
        "test-map-1",
    )
    robots = tuple(
        replace(
            s.robots[0],
            id=str(i + 1),
            vertex=v,
            parking=parks[i],
            orientation=D(0),
            phase=TaskPhase.IDLE,
            task_id=None,
            load=D(0),
            mode=RobotMode.STOPPED,
        )
        for i, v in enumerate(starts)
    )
    return replace(
        s,
        id="small",
        context_version=1,
        catalog_version="small-v1",
        timebase=TimeBase(D(1)),
        now=0,
        horizon=12,
        known_from=-2,
        known_until=100,
        graph=graph,
        resource_map=resource_map,
        robots=robots,
        tasks=(),
        assignments=(),
        locked_prefixes=(),
        external_reservations=(),
    )


@pytest.fixture
def line(example):
    return scenario(
        example,
        {"A": (0, 0), "B": (1, 0), "C": (2, 0)},
        (("A", "B"), ("B", "C")),
        ("A",),
        ("C",),
    )


@pytest.fixture
def transit(example):
    return scenario(
        example,
        {"A": (0, 0), "B": (1, 0), "C": (2, 0)},
        (("A", "B"), ("B", "C")),
        ("A",),
        ("C",),
        ("A", "C"),
        (CriticalZone("zone", ("AB", "BC"), ("B",), ("A",), ("C",), "Z"),),
    )


@pytest.fixture
def diamond(example):
    return scenario(
        example,
        {"A": (0, 0), "B": (1, 0), "C": (2, 0), "D": (1, 1)},
        (("A", "B"), ("B", "C"), ("A", "D"), ("D", "C")),
        ("A",),
        ("C",),
    )


@pytest.fixture
def blocker(example):
    s = scenario(
        example,
        {"A": (0, 0), "B": (1, 0), "C": (2, 0), "D": (1, 1)},
        (("A", "B"), ("B", "C"), ("B", "D")),
        ("A", "B"),
        ("C", "D"),
    )
    return replace(
        s,
        robots=(
            s.robots[0],
            replace(s.robots[1], orientation=s.graph.heading(s.graph.edge("BD"))),
        ),
    )

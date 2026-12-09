from dataclasses import replace
from decimal import Decimal as D
import pytest
from mhbo_warehouse.domain.graph import WarehouseGraph, Vertex, Edge
from mhbo_warehouse.domain.tasks import TransportTask
from mhbo_warehouse.domain.snapshots import Assignment
from mhbo_warehouse.domain.robots import TaskPhase
from mhbo_warehouse.motion.timebase import TimeBase
from mhbo_warehouse.resources.model import (
    WarehouseResourceMap,
    Resource,
    ResourceBinding,
)
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.planning.budgets import SearchBudget, SearchLimits
from mhbo_warehouse.optimization.config import MHBOConfig


def config(**kw):
    values = dict(
        p_max=2,
        e_init=4,
        e_fill=2,
        g_max=3,
        g_stall=2,
        s_max=2,
        s_min=0.01,
        s_lo=0.5,
        s_hi=0.5,
        alpha_m=0.9,
        energy=1.0,
        energy_step=0.25,
        mutation_probability=0.3,
        worker_evals=2,
        r_max=1,
        boundary_test=True,
    )
    return MHBOConfig(**(values | kw))


def budget(evals=30, **kwargs):
    return SearchBudget(
        limits=SearchLimits(evals=evals),
        max_checks=10000000,
        max_reservations=2000000,
        **kwargs,
    )


@pytest.fixture
def tiny(example):
    s, _ = example
    vertices = tuple(
        Vertex(f"{p}{i}", D(x), D(i * 4), D(".4"))
        for i in range(2)
        for p, x in [("A", 0), ("B", 1), ("C", 2)]
    )
    edges = tuple(
        Edge(f"{a}{b}{i}", f"{a}{i}", f"{b}{i}", D(1), D(1), D(1))
        for i in range(2)
        for a, b in [("A", "B"), ("B", "C")]
    )
    graph = WarehouseGraph(vertices, edges)
    resources = tuple(Resource(v.id, 1) for v in vertices) + tuple(
        Resource(e.id, 1) for e in edges
    )
    rm = WarehouseResourceMap(
        resources,
        tuple(ResourceBinding(v.id, (v.id,)) for v in vertices),
        tuple(ResourceBinding(e.id, (e.id,)) for e in edges),
        tuple(v.id for v in vertices),
        (),
        (),
        D(".05"),
        "verified separated lanes",
        "test",
    )
    robots = tuple(
        replace(
            s.robots[0],
            id=str(i),
            vertex=f"A{i}",
            parking=f"C{i}",
            orientation=D(0),
            task_id=f"q{i}",
            phase=TaskPhase.PICKUP,
        )
        for i in range(2)
    )
    tasks = tuple(
        TransportTask(f"q{i}", f"A{i}", f"B{i}", 0, D(0), D(0), D(1)) for i in range(2)
    )
    return replace(
        s,
        id="tiny",
        graph=graph,
        resource_map=rm,
        timebase=TimeBase(D(1)),
        horizon=5,
        robots=robots,
        tasks=tasks,
        assignments=tuple(Assignment(f"q{i}", str(i)) for i in range(2)),
        locked_prefixes=(),
        external_reservations=(),
    )


@pytest.fixture
def tiny_catalogs(tiny):
    result = generate_catalogs(tiny, budget())
    assert result.status == "VALID", result
    return result.catalogs

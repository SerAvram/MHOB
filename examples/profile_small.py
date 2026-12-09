"""Bounded implementation diagnostic, not a thesis benchmark.

Run from project root: python examples/profile_small.py --robots 10
Use --robots 0 for the existing three-robot intersection scenario.
"""

import argparse
import cProfile
from dataclasses import replace
from decimal import Decimal
import io
import json
from pathlib import Path
import platform
import pstats
import resource
import tracemalloc

from mhbo_warehouse.domain.graph import WarehouseGraph, Vertex, Edge
from mhbo_warehouse.domain.robots import TaskPhase
from mhbo_warehouse.io.schemas import load_snapshot, encode
from mhbo_warehouse.planning.baseline import plan_baseline
from mhbo_warehouse.planning.budgets import SearchBudget
from mhbo_warehouse.resources.model import (
    WarehouseResourceMap,
    Resource,
    ResourceBinding,
)


def lanes(template, n):
    vertices = []
    edges = []
    robots = []
    for i in range(n):
        a, b, p = (f"{kind}{i:02}" for kind in ("A", "B", "P"))
        vertices.extend(
            Vertex(name, Decimal(x), Decimal(4 * i), Decimal(".4"))
            for name, x in ((a, 0), (b, 4), (p, 6))
        )
        edges.extend(
            Edge(x + y, x, y, Decimal(length), Decimal(1), Decimal(1))
            for x, y, length in ((a, b, 4), (b, p, 2))
        )
        robots.append(
            replace(
                template.robots[0],
                id=f"{i:02}",
                vertex=a,
                parking=p,
                orientation=Decimal(0),
                phase=TaskPhase.IDLE,
                task_id=None,
            )
        )
    graph = WarehouseGraph(tuple(vertices), tuple(edges))
    rm = WarehouseResourceMap(
        tuple(Resource(x.id, 1, 2) for x in vertices + edges),
        tuple(ResourceBinding(v.id, (v.id,)) for v in vertices),
        tuple(ResourceBinding(e.id, (e.id,)) for e in edges),
        tuple(v.id for v in vertices),
        (),
        (),
        Decimal(".05"),
        "Parallel straight lanes spaced 4m; vertex discs radius .4m; exclusive edges; diagnostic only",
        "lanes-v1",
    )
    return replace(
        template,
        id=f"lanes-{n}",
        catalog_version="lanes-v1",
        graph=graph,
        resource_map=rm,
        robots=tuple(robots),
        tasks=(),
        assignments=(),
        horizon=120,
    )


def execute(snapshot):
    budget = SearchBudget(max_checks=30_000_000, max_reservations=3_000_000)
    result, catalogs = plan_baseline(snapshot, budget)
    return result, catalogs, budget


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--robots", type=int, choices=(0, 1, 10), default=0)
    args = parser.parse_args()
    base = load_snapshot(Path(__file__).with_name("three_robots.scenario.json"))
    snapshot = base if args.robots == 0 else lanes(base, args.robots)
    result, catalogs, budget = execute(snapshot)
    uninstrumented = budget.report()
    profiler = cProfile.Profile()
    tracemalloc.start()
    profiler.enable()
    repeated, _, measured = execute(snapshot)
    instrumented = measured.report()
    profiler.disable()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    stream = io.StringIO()
    pstats.Stats(profiler, stream=stream).strip_dirs().sort_stats(
        "cumulative"
    ).print_stats(12)
    counts_equal = (
        budget.counts == measured.counts
        and budget.checks == measured.checks
        and budget.reservations == measured.reservations
    )
    print(
        json.dumps(
            {
                "case": "intersection-3"
                if args.robots == 0
                else f"lanes-{args.robots}",
                "platform": platform.platform(),
                "python": platform.python_version(),
                "robots": len(snapshot.robots),
                "vertices": len(snapshot.graph.vertices),
                "edges": len(snapshot.graph.edges),
                "horizon_ticks": snapshot.horizon,
                "status": result.status,
                "metrics": encode(result.metrics),
                "catalog_id": catalogs.catalog_id if catalogs else None,
                "uninstrumented": uninstrumented,
                "instrumented": instrumented,
                "tracemalloc_peak_bytes": peak,
                "process_ru_maxrss_kib": resource.getrusage(
                    resource.RUSAGE_SELF
                ).ru_maxrss,
                "same_plan_and_counters": result == repeated and counts_equal,
                "profile": stream.getvalue(),
            },
            indent=2,
        )
    )
    return 0 if result.status == "VALID" and result == repeated and counts_equal else 1


if __name__ == "__main__":
    raise SystemExit(main())

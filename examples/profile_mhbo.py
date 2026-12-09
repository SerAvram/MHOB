"""Small real-MHBO diagnostics, no performance comparison or synthetic fitness.
Run: python examples/profile_mhbo.py --case corridor --output /tmp/profile.json
"""

import argparse
import cProfile
from dataclasses import replace
from decimal import Decimal as D
import io
import json
from pathlib import Path
import platform
import pstats
import resource
from time import monotonic
import tracemalloc
from mhbo_warehouse.domain.graph import WarehouseGraph, Vertex, Edge
from mhbo_warehouse.domain.tasks import TransportTask
from mhbo_warehouse.domain.snapshots import Assignment
from mhbo_warehouse.domain.robots import TaskPhase
from mhbo_warehouse.motion.timebase import TimeBase
from mhbo_warehouse.resources.model import (
    WarehouseResourceMap,
    Resource,
    ResourceBinding,
    CriticalZone,
)
from mhbo_warehouse.io.schemas import load_snapshot, dump_snapshot, encode
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.planning.budgets import SearchBudget, SearchLimits
from mhbo_warehouse.planning.evaluation import evaluate
from mhbo_warehouse.planning.baseline import canonical_genotype
from mhbo_warehouse.optimization.config import load_config
from mhbo_warehouse.optimization.mhbo import optimize_mhbo_w
from mhbo_warehouse.validation.validator import validate


def synthetic(template, case):
    n = 3 if case == "corridor" else 4
    coords = {}
    pairs = []
    if case == "corridor":
        coords = {"U": (0, 0), "V": (3, 0)}
        for i in range(n):
            coords[f"A{i}"] = (-3, 3 * (i - 1))
            coords[f"P{i}"] = (6, 3 * (i - 1))
            pairs.extend([(f"A{i}", "U"), ("V", f"P{i}")])
        pairs.append(("U", "V"))
    else:
        for i in range(n):
            coords.update(
                {f"A{i}": (0, i * 4), f"B{i}": (1, i * 4), f"P{i}": (2, i * 4)}
            )
            pairs.extend([(f"A{i}", f"B{i}"), (f"B{i}", f"P{i}")])
    vertices = tuple(
        Vertex(v, D(x), D(y), D(".4")) for v, (x, y) in sorted(coords.items())
    )
    edges = tuple(
        Edge(
            a + "-" + b,
            a,
            b,
            (
                (D(coords[a][0]) - D(coords[b][0])) ** 2
                + (D(coords[a][1]) - D(coords[b][1])) ** 2
            ).sqrt(),
            D(1),
            D(1),
        )
        for a, b in pairs
    )
    graph = WarehouseGraph(vertices, edges)
    if case == "corridor":
        zones = (
            CriticalZone(
                "corridor",
                ("U-V",),
                ("U", "V"),
                tuple(f"A{i}" for i in range(n)),
                tuple(f"P{i}" for i in range(n)),
                "Z",
            ),
        )
        holding = tuple(f"{kind}{i}" for i in range(n) for kind in ("A", "P"))
    else:
        zones = tuple(
            CriticalZone(
                "gate-" + str(j),
                tuple(e.id for e in edges if e.source.startswith(a)),
                (),
                tuple(f"{a}{i}" for i in range(n)),
                tuple(f"{b}{i}" for i in range(n)),
                f"Z{j}",
            )
            for j, (a, b) in enumerate([("A", "B"), ("B", "P")])
        )
        holding = tuple(coords)
    resources = (
        tuple(Resource(v.id, 1) for v in vertices)
        + tuple(Resource(e.id, 1) for e in edges)
        + tuple(Resource(z.resource_id, 1) for z in zones)
    )
    # Conservatively serialize fan-in/fan-out maneuvers via shared node bindings;
    # crossings of diagonal branches occur only at U/V. Gate fixture deliberately
    # adds cross-lane shared equipment resources, not a claim of geometric contact.
    rm = WarehouseResourceMap(
        resources,
        tuple(ResourceBinding(v.id, (v.id,)) for v in vertices),
        tuple(
            ResourceBinding(
                e.id, (e.id,) + tuple(z.resource_id for z in zones if e.id in z.edges)
            )
            for e in edges
        ),
        holding,
        zones,
        (),
        D(".05"),
        "Diagnostic hand-audited graph; common vertices serialize fans; gates are shared equipment",
        "profile-v1",
    )
    robots = tuple(
        replace(
            template.robots[0],
            id=str(i),
            vertex=f"A{i}",
            parking=f"P{i}",
            task_id=f"q{i}",
            phase=TaskPhase.PICKUP,
            orientation=graph.heading(next(e for e in edges if e.source == f"A{i}")),
        )
        for i in range(n)
    )
    tasks = tuple(
        TransportTask(
            f"q{i}",
            f"A{i}",
            f"P{i}" if case == "corridor" else f"B{i}",
            0,
            D(0),
            D(1),
            D(1),
        )
        for i in range(n)
    )
    return replace(
        template,
        id="profile-" + case,
        catalog_version="profile-v1",
        graph=graph,
        resource_map=rm,
        robots=robots,
        tasks=tasks,
        assignments=tuple(Assignment(f"q{i}", str(i)) for i in range(n)),
        timebase=TimeBase(D(1)),
        horizon=60 if case == "corridor" else 18,
        locked_prefixes=(),
        external_reservations=(),
    )


def build(case):
    s = load_snapshot(Path(__file__).with_name("three_robots.scenario.json"))
    if case == "single":
        return replace(
            s,
            id="single-delivery",
            robots=(s.robots[0],),
            tasks=(s.tasks[0],),
            assignments=(s.assignments[0],),
        )
    if case in ("corridor", "gates"):
        return synthetic(s, case)
    return s


def fresh_budget(case):
    return SearchBudget(
        max_checks=20_000_000,
        max_reservations=5_000_000,
        limits=SearchLimits(
            evals=2 if case == "limited" else 16,
            decodes=16,
            labels=200000,
            alternatives=2000000,
        ),
    )


def execute(s, case, cfg):
    b = fresh_budget(case)
    start = monotonic()
    generated = generate_catalogs(s, b)
    if generated.catalogs is None:
        raise RuntimeError(str(generated))
    r = optimize_mhbo_w(s, generated.catalogs, b, cfg, 42)
    duration = monotonic() - start
    return r, b, generated.catalogs, duration


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "--case",
        choices=("single", "intersection", "gates", "corridor", "limited"),
        required=True,
    )
    p.add_argument("--output", required=True)
    p.add_argument("--write-scenario")
    a = p.parse_args()
    s = build(a.case)
    cfg = replace(
        load_config(Path(__file__).with_name("mhbo_small.json")),
        g_max=2,
        g_stall=2,
        worker_evals=1,
    )
    if a.case == "limited":
        cfg = replace(cfg, boundary_test=True)
    if a.write_scenario:
        dump_snapshot(s, a.write_scenario)
    result, b, c, total = execute(s, a.case, cfg)
    baseline_budget = fresh_budget("intersection")
    start = monotonic()
    once = evaluate(s, c, canonical_genotype(s, c), baseline_budget)
    one_eval = monotonic() - start
    profiler = cProfile.Profile()
    tracemalloc.start()
    profiler.enable()
    repeated, b2, _, instrumented = execute(s, a.case, cfg)
    profiler.disable()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    stream = io.StringIO()
    pstats.Stats(profiler, stream=stream).strip_dirs().sort_stats(
        "cumulative"
    ).print_stats(12)
    equal = (
        result.plan == repeated.plan
        and b.counts == b2.counts
        and result.flights == repeated.flights
    )
    validation = validate(s, result.plan).status if result.plan else None
    report = dict(
        case=a.case,
        python=platform.python_version(),
        platform=platform.platform(),
        config=encode(cfg),
        search_limits=encode(b.limits),
        max_checks=b.max_checks,
        max_reservations=b.max_reservations,
        vertices=len(s.graph.vertices),
        edges=len(s.graph.edges),
        robots=len(s.robots),
        horizon_ticks=s.horizon,
        status=result.status,
        termination=result.termination_reason,
        repeat_status=repeated.status,
        repeat_termination=repeated.termination_reason,
        repeat_equal=equal,
        independent_validation=validation,
        wall_seconds=total,
        one_eval_seconds=one_eval,
        one_eval_status=once.status,
        peak_python_bytes=peak,
        peak_process_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        counts=b.report(),
        init_remaining_evals=max(0, b.limits.evals - b.value("init_evals")),
        valid_fraction=b.counts.get("valid", 0) / max(1, b.value("evals")),
        interrupted_runs=sum(
            "limit" in x.termination_reason.lower()
            or "deadline" in x.termination_reason.lower()
            for x in (result, repeated)
        ),
        runs=2,
        instrumented_wall_seconds=instrumented,
        profile_top=stream.getvalue(),
    )
    Path(a.output).write_text(
        json.dumps(encode(report), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "case",
                    "status",
                    "termination",
                    "wall_seconds",
                    "repeat_equal",
                    "independent_validation",
                )
            }
        )
    )
    if result.status != "VALID" or not equal or validation != "VALID":
        raise SystemExit(1)


if __name__ == "__main__":
    main()

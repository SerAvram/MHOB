"""Real D-ABC diagnostic profiles, not an effectiveness benchmark."""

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
from profile_mhbo import build, fresh_budget
from mhbo_warehouse.domain.graph import Vertex, Edge
from mhbo_warehouse.resources.model import Resource, ResourceBinding
from mhbo_warehouse.io.schemas import encode, dump_snapshot
from mhbo_warehouse.planning.catalogs import generate_catalogs
from mhbo_warehouse.planning.baseline import canonical_genotype
from mhbo_warehouse.planning.evaluation import evaluate
from mhbo_warehouse.optimization.abc import optimize_dabc
from mhbo_warehouse.optimization.abc_config import ABCConfig
from mhbo_warehouse.validation.validator import validate


def alternatives():
    """Four lanes with shared gates; lane zero has an additional bypass of gate 0."""
    s = build("gates")
    v = Vertex("D0", D(".5"), D("-1"), D(".4"))
    edges = (
        Edge("A0-D0", "A0", "D0", D("1.25").sqrt(), D(1), D(1)),
        Edge("D0-B0", "D0", "B0", D("1.25").sqrt(), D(1), D(1)),
    )
    rm = replace(
        s.resource_map,
        resources=s.resource_map.resources
        + (Resource("D0", 1),)
        + tuple(Resource(e.id, 1) for e in edges),
        vertex_bindings=s.resource_map.vertex_bindings
        + (ResourceBinding("D0", ("D0",)),),
        edge_bindings=s.resource_map.edge_bindings
        + tuple(ResourceBinding(e.id, (e.id,)) for e in edges),
        holding=s.resource_map.holding + ("D0",),
        version="abc-alternatives-v1",
    )
    return replace(
        s,
        id="abc-alternatives",
        graph=replace(
            s.graph, vertices=s.graph.vertices + (v,), edges=s.graph.edges + edges
        ),
        resource_map=rm,
        horizon=35,
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "--case",
        choices=("single", "intersection", "corridor", "alternatives", "limited"),
        required=True,
    )
    p.add_argument("--output", required=True)
    p.add_argument("--write-scenario")
    a = p.parse_args()
    s = alternatives() if a.case == "alternatives" else build(a.case)
    cfg = ABCConfig(3, 3, 1, 2, 6, 1, a.case == "limited")

    def execute():
        b = fresh_budget(a.case)
        b.limits = replace(b.limits, evals=2 if a.case == "limited" else 24, decodes=24)
        t = monotonic()
        c = generate_catalogs(s, b).catalogs
        if c is None:
            raise RuntimeError("Catalog failed")
        r = optimize_dabc(s, c, b, cfg, 42)
        return r, b, c, monotonic() - t

    if a.write_scenario:
        dump_snapshot(s, a.write_scenario)
    result, b, c, wall = execute()
    b0 = fresh_budget("intersection")
    t = monotonic()
    e = evaluate(s, c, canonical_genotype(s, c), b0)
    evaltime = monotonic() - t
    profiler = cProfile.Profile()
    tracemalloc.start()
    profiler.enable()
    repeat, br, _, instrumented = execute()
    profiler.disable()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    stream = io.StringIO()
    pstats.Stats(profiler, stream=stream).strip_dirs().sort_stats(
        "cumulative"
    ).print_stats(12)
    equal = (
        result.plan == repeat.plan
        and result.events == repeat.events
        and b.counts == br.counts
        and result.search_counts == repeat.search_counts
    )
    valid = validate(s, result.plan).status if result.plan else None
    report = dict(
        case=a.case,
        python=platform.python_version(),
        platform=platform.platform(),
        config=encode(cfg),
        config_id=cfg.config_id,
        snapshot_fingerprint=c.snapshot_fingerprint,
        catalog_id=c.catalog_id,
        catalog_sizes=[len(r.routes) for r in c.robots],
        search_limits=encode(b.limits),
        max_checks=b.max_checks,
        max_reservations=b.max_reservations,
        robots=len(s.robots),
        vertices=len(s.graph.vertices),
        edges=len(s.graph.edges),
        status=result.status,
        termination=result.termination_reason,
        wall_seconds=wall,
        one_eval_seconds=evaltime,
        one_eval_status=e.status,
        peak_python_bytes=peak,
        peak_process_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        counters=b.report(),
        search_counts=result.search_counts,
        initialization=result.initialization,
        valid_fraction=b.value("valid") / max(1, b.value("evals")),
        duplicate_fraction=result.search_counts["repeated_genotypes"]
        / max(1, b.value("evals")),
        repeat_equal=equal,
        independent_validation=valid,
        instrumented_wall_seconds=instrumented,
        profile_top=stream.getvalue(),
    )
    Path(a.output).write_text(
        json.dumps(encode(report), ensure_ascii=False, indent=2) + "\n"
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
    if result.status != "VALID" or not equal or valid != "VALID":
        raise SystemExit(1)


if __name__ == "__main__":
    main()

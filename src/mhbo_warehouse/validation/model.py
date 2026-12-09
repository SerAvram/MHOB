"""Snapshot consistency before plan validation; no repairs or inferred map links."""

from dataclasses import fields
from decimal import Decimal
from mhbo_warehouse.errors import ModelError
from mhbo_warehouse.domain.snapshots import PlanningSnapshot
from mhbo_warehouse.domain.robots import TaskPhase, RobotMode
from mhbo_warehouse.io.schemas import check_types


def require(condition, message):
    if not condition:
        raise ModelError(message)


def unique(items, label):
    ids = [x.id for x in items]
    require(
        all(isinstance(x, str) and x and x.strip() == x for x in ids),
        f"{label}: empty/noncanonical ID",
    )
    require(len(ids) == len(set(ids)), f"{label}: duplicate ID")


def validate_snapshot(snapshot: PlanningSnapshot, budget):
    check_types(snapshot, PlanningSnapshot, budget)
    s = snapshot
    g = s.graph
    rm = s.resource_map
    require(bool(s.id) and bool(s.catalog_version), "Missing context identifiers")
    require(
        min(s.context_version, s.assignment_version, s.locked_version) >= 0,
        "Negative version",
    )
    require(s.horizon > s.now, "Horizon must be after snapshot time")
    for group, label in (
        (g.vertices, "vertices"),
        (g.edges, "edges"),
        (rm.resources, "resources"),
        (rm.zones, "zones"),
        (s.specifications, "specifications"),
        (s.robots, "robots"),
        (s.tasks, "tasks"),
    ):
        unique(group, label)
    require(
        bool(g.vertices) and bool(s.robots) and bool(s.specifications),
        "Empty warehouse/fleet/specifications",
    )
    nodes = {v.id for v in g.vertices}
    edges = {e.id for e in g.edges}
    resources = {r.id for r in rm.resources}
    robots = {r.id: r for r in s.robots}
    tasks = {q.id: q for q in s.tasks}
    specs = {x.id: x for x in s.specifications}
    require(
        rm.clearance > 0 and bool(rm.geometry_evidence) and bool(rm.version),
        "Map needs clearance and geometry provenance",
    )
    for r in rm.resources:
        budget.consume()
        require(r.capacity > 0 and r.guard_ticks >= 0, "Invalid capacity/guard")
    guard = max((r.guard_ticks for r in rm.resources), default=0)
    require(
        s.known_from <= s.now - guard and s.known_until >= s.horizon + guard,
        "Incomplete reservation-history/window coverage",
    )
    for bindings, ids, label in (
        (rm.vertex_bindings, nodes, "vertex"),
        (rm.edge_bindings, edges, "edge"),
    ):
        keys = [b.object_id for b in bindings]
        require(
            set(keys) == ids and len(keys) == len(ids),
            f"Incomplete/duplicate {label} bindings",
        )
        for b in bindings:
            budget.consume()
            require(
                bool(b.resources)
                and len(set(b.resources)) == len(b.resources)
                and set(b.resources) <= resources,
                "Unknown/duplicate/empty resource binding",
            )
    require(
        set(rm.holding) <= nodes and len(set(rm.holding)) == len(rm.holding),
        "Invalid holding vertices",
    )
    signatures = {
        tuple(getattr(x, f.name) for f in fields(x) if f.name != "id")
        for x in s.specifications
    }
    require(
        len(signatures) == 1,
        "Base thesis model requires homogeneous robot specifications",
    )
    for spec in s.specifications:
        require(
            all(getattr(spec, f.name) > 0 for f in fields(spec) if f.name != "id"),
            "Robot physical values must be positive",
        )
        require(
            spec.acceleration <= spec.braking_limit,
            "Symmetric normative acceleration exceeds braking limit",
        )
    for v in g.vertices:
        budget.consume()
        require(v.free_radius > 0, "Invalid vertex clearance disc")
    for e in g.edges:
        budget.consume()
        require(
            e.source in nodes and e.target in nodes and e.source != e.target,
            "Invalid oriented edge",
        )
        require(
            min(e.length, e.width, e.speed_limit) > 0, "Nonpositive edge characteristic"
        )
        a, b = g.vertex(e.source), g.vertex(e.target)
        actual = ((b.x - a.x) ** 2 + (b.y - a.y) ** 2).sqrt()
        require(
            abs(actual - e.length) <= Decimal("1e-8") * max(Decimal(1), e.length),
            "Straight-edge length disagrees with coordinates",
        )
        require(
            any(rm.resource(r).capacity == 1 for r in rm.for_edge(e.id)),
            "Base full-edge occupancy needs an exclusive edge/conflict resource",
        )
    for z in rm.zones:
        budget.consume()
        require(
            bool(z.edges) and set(z.edges) <= edges and z.resource_id in resources,
            "Invalid zone edges/resource",
        )
        require(
            bool(z.exit_buffers) and set(z.exit_buffers) <= set(rm.holding),
            "Zone needs holding exit buffers",
        )
        require(
            set(z.upstream_holding) <= set(rm.holding)
            and set(z.interior_vertices) <= nodes,
            "Invalid zone holding/interior",
        )
        require(
            not set(z.interior_vertices) & set(rm.holding),
            "Zone interiors cannot permit planned waiting",
        )
        require(
            all(z.resource_id in rm.for_edge(e) for e in z.edges),
            "Zone resource missing from traversing edge",
        )
    maneuvers = (
        {"edge:" + e for e in edges}
        | {"node:" + v for v in nodes}
        | {"turn:" + v for v in nodes}
        | {"external"}
    )
    require(
        all(a in maneuvers and b in maneuvers for a, b in rm.incompatible),
        "Unknown incompatible maneuver",
    )
    incompatible = {frozenset(p) for p in rm.incompatible}

    # Necessary center-line coverage check; does NOT certify all swept footprints.
    def cross(a, b, c):
        return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)

    for i, e in enumerate(g.edges):
        for f in g.edges[i + 1 :]:
            budget.consume()
            a, b, c, d = map(g.vertex, (e.source, e.target, f.source, f.target))
            proper = (
                cross(a, b, c) * cross(a, b, d) < 0
                and cross(c, d, a) * cross(c, d, b) < 0
            )
            reverse = e.source == f.target and e.target == f.source
            if proper or reverse:
                covered = set(rm.for_edge(e.id)) & set(rm.for_edge(f.id))
                require(
                    any(rm.resource(r).capacity == 1 for r in covered)
                    or frozenset(("edge:" + e.id, "edge:" + f.id)) in incompatible,
                    "Crossing/reverse edges lack shared resource or geometric incompatibility",
                )
    require(
        len({r.parking for r in s.robots}) == len(s.robots),
        "Personal parking must be distinct",
    )
    for r in s.robots:
        budget.consume()
        require(
            r.specification_id in specs and r.parking in rm.holding,
            "Unknown robot specification/parking",
        )
        require(
            r.plan_version >= 0
            and r.speed >= 0
            and r.edge_distance >= 0
            and r.load >= 0
            and r.service_remaining_ticks >= 0,
            "Invalid robot state",
        )
        require(
            (r.vertex is not None) != (r.edge_id is not None),
            "Exactly one vertex or edge pose required",
        )
        require(
            r.vertex in nodes if r.vertex is not None else r.edge_id in edges,
            "Unknown actual pose",
        )
        require(r.task_id is None or r.task_id in tasks, "Unknown robot mission")
        require(
            (r.phase == TaskPhase.IDLE) == (r.task_id is None),
            "Idle/mission state mismatch",
        )
        require(
            r.service_kind in (None, "pickup", "delivery"),
            "Invalid in-progress service kind",
        )
        require(
            (r.service_kind is None) == (r.service_remaining_ticks == 0),
            "Service remaining state mismatch",
        )
        if r.vertex is not None:
            require(
                r.speed == 0 and r.edge_distance == 0,
                "Vertex pose cannot have translational motion",
            )
        else:
            require(
                r.edge_distance <= g.edge(r.edge_id).length
                and r.mode == RobotMode.MOVING
                and r.angular_speed == 0,
                "Invalid moving edge state",
            )
        require(
            (r.service_kind is not None) == (r.mode == RobotMode.SERVICE),
            "Mode/service mismatch",
        )
        if r.service_kind is not None:
            q = tasks.get(r.task_id)
            require(
                q is not None
                and (
                    (
                        r.service_kind == "pickup"
                        and r.phase == TaskPhase.PICKUP
                        and r.vertex == q.pickup
                    )
                    or (
                        r.service_kind == "delivery"
                        and r.phase == TaskPhase.LOADED
                        and r.vertex == q.delivery
                    )
                ),
                "Invalid in-progress service location/phase",
            )
        spec = specs[r.specification_id]
        require(r.load <= spec.payload_capacity, "Overloaded snapshot")
        if r.task_id:
            q = tasks[r.task_id]
            require(
                r.load == (q.mass if r.phase == TaskPhase.LOADED else 0),
                "Snapshot load/phase mismatch",
            )
        else:
            require(r.load == 0, "Idle robot has load")
    require(
        len({a.task_id for a in s.assignments}) == len(s.assignments)
        and len({a.robot_id for a in s.assignments}) == len(s.assignments),
        "Assignments must be injective",
    )
    for q in s.tasks:
        budget.consume()
        require(
            q.pickup in nodes
            and q.delivery in nodes
            and q.mass >= 0
            and q.pickup_seconds >= 0
            and q.delivery_seconds >= 0,
            "Invalid task",
        )
    for a in s.assignments:
        require(a.task_id in tasks and a.robot_id in robots, "Unknown assignment")
        r = robots[a.robot_id]
        q = tasks[a.task_id]
        require(q.release_tick <= s.now, "Future task in active snapshot")
        require(
            r.task_id == a.task_id and r.phase in (TaskPhase.PICKUP, TaskPhase.LOADED),
            "Assignment/state mismatch",
        )
        require(
            q.mass <= specs[r.specification_id].payload_capacity,
            "Assigned load exceeds payload",
        )
    assigned = {a.robot_id for a in s.assignments}
    require(
        all(
            r.id in assigned
            for r in s.robots
            if r.phase in (TaskPhase.PICKUP, TaskPhase.LOADED)
        ),
        "Active robot without assignment",
    )
    prefix_ids = [p.robot_id for p in s.locked_prefixes]
    require(
        len(set(prefix_ids)) == len(prefix_ids) and set(prefix_ids) <= set(robots),
        "Invalid locked-prefix IDs",
    )
    for p in s.locked_prefixes:
        require(
            bool(p.operations) and p.anchor.vertex in nodes and p.anchor.tick <= s.now,
            "Invalid locked anchor",
        )
        require(
            p.operations[0].start == p.anchor.tick
            and p.operations[-1].end is not None
            and p.operations[-1].end >= s.now,
            "Locked prefix must span snapshot time",
        )
        require(
            p.anchor.task_id == robots[p.robot_id].task_id, "Prefix mission mismatch"
        )
        require(
            (p.anchor.phase == TaskPhase.IDLE) == (p.anchor.task_id is None),
            "Prefix anchor phase/mission mismatch",
        )
        require(
            p.anchor.load >= 0
            and p.anchor.service_remaining_ticks >= 0
            and p.anchor.service_kind in (None, "pickup", "delivery"),
            "Invalid prefix anchor service/load",
        )
        require(
            (p.anchor.service_kind is None) == (p.anchor.service_remaining_ticks == 0),
            "Prefix anchor remaining-service mismatch",
        )
    for r in s.robots:
        if r.id not in prefix_ids:
            require(
                r.vertex is not None
                and r.speed == 0
                and r.angular_speed == 0
                and r.edge_distance == 0
                and r.mode in (RobotMode.STOPPED, RobotMode.SERVICE),
                "Moving robot requires locked prefix",
            )
    for ext in s.external_reservations:
        budget.consume()
        require(
            ext.resource_id in resources and bool(ext.owner) and bool(ext.operation_id),
            "Invalid external reservation",
        )
        require(
            ext.nominal.end is None or ext.nominal.end >= ext.nominal.start,
            "Negative external duration",
        )
        require(
            ext.guard_ticks >= rm.resource(ext.resource_id).guard_ticks,
            "External reservation guard is too small",
        )
        require(ext.maneuver in maneuvers, "Unknown external maneuver")

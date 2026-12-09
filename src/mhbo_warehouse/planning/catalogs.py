"""Immutable full-route catalogs. Generated and explicit reference orders are distinct."""

from dataclasses import dataclass
from decimal import Decimal
from itertools import product
from mhbo_warehouse.domain.immutable import ImmutableRecord
from mhbo_warehouse.domain.robots import TaskPhase as P
from mhbo_warehouse.domain.plans import OperationKind as K
from mhbo_warehouse.motion.kinematics import (
    travel_profile,
    turn_profile,
    angle_delta,
    ANGLE_TOLERANCE,
)
from mhbo_warehouse.errors import ModelError, LimitReached
from .context import prepare_context, fingerprint
from .route_search import path_alternatives
from .results import Status, issue


@dataclass(frozen=True, slots=True)
class RouteStep(ImmutableRecord):
    vertex: str
    services: tuple[tuple[str, int], ...]
    orientation: Decimal
    turn_ticks: int
    edge_id: str | None
    travel_ticks: int


@dataclass(frozen=True, slots=True)
class Route(ImmutableRecord):
    robot_id: str
    edges: tuple[str, ...]
    vertices: tuple[str, ...]
    steps: tuple[RouteStep, ...]
    free_ticks: int
    length: Decimal


@dataclass(frozen=True, slots=True)
class RobotCatalog(ImmutableRecord):
    robot_id: str
    routes: tuple[Route, ...]


@dataclass(frozen=True, slots=True)
class RouteCatalogs(ImmutableRecord):
    snapshot_fingerprint: str
    catalog_version: str
    catalog_id: str
    order_policy: str
    robots: tuple[RobotCatalog, ...]

    def for_robot(self, rid):
        return next(c.routes for c in self.robots if c.robot_id == rid)


@dataclass(frozen=True, slots=True)
class CatalogResult:
    status: Status
    catalogs: RouteCatalogs | None = None
    issues: tuple = ()


def compile_route(context, rid, edges, budget):
    s = context.snapshot
    if any(e not in {edge.id for edge in s.graph.edges} for e in edges):
        raise ModelError("Unknown edge in explicit route")
    start = context.start(rid)
    robot = next(r for r in s.robots if r.id == rid)
    spec = next(x for x in s.specifications if x.id == robot.specification_id)
    task = next((q for q in s.tasks if q.id == robot.task_id), None)
    state = start.state
    node = state.vertex
    phase = state.phase
    orientation = state.orientation
    remaining = state.service_remaining_ticks
    vertices = [node]
    steps = []
    total = 0
    length = Decimal(0)
    footprint = (spec.length**2 + spec.width**2).sqrt() / 2 + s.resource_map.clearance
    for index, edge_id in enumerate(edges + (None,)):
        budget.consume()
        v = s.graph.vertex(node)
        if footprint > v.free_radius or (
            v.allowed_orientations
            and not any(
                angle_delta(orientation, x) <= ANGLE_TOLERANCE
                for x in v.allowed_orientations
            )
        ):
            raise ModelError("Geometrically forbidden vertex/orientation")
        services = []
        if task and phase == P.PICKUP and node == task.pickup:
            ticks = (
                remaining
                if state.service_kind == "pickup" and index == 0
                else s.timebase.duration_ticks(task.pickup_seconds)
            )
            services.append((K.PICKUP.value, ticks))
            phase = P.LOADED
        if task and phase == P.LOADED and node == task.delivery:
            ticks = (
                remaining
                if state.service_kind == "delivery" and index == 0
                else s.timebase.duration_ticks(task.delivery_seconds)
            )
            services.append((K.DELIVERY.value, ticks))
            phase = P.DELIVERED
        turn = 0
        travel = 0
        if edge_id is not None:
            e = s.graph.edge(edge_id)
            if e.source != node or e.width < spec.width + 2 * s.resource_map.clearance:
                raise ModelError("Disconnected/narrow route")
            if any(r.id != rid and r.parking == e.target for r in s.robots):
                raise ModelError("Foreign parking in route")
            heading = s.graph.heading(e)
            angle = angle_delta(orientation, heading)
            if angle > ANGLE_TOLERANCE:
                if v.allowed_orientations and not any(
                    angle_delta(heading, x) <= ANGLE_TOLERANCE
                    for x in v.allowed_orientations
                ):
                    raise ModelError("Forbidden departure orientation")
                turn = turn_profile(
                    angle, spec.angular_speed, spec.angular_acceleration, s.timebase
                ).ticks
            orientation = heading
            travel = travel_profile(
                e.length,
                spec.max_speed,
                e.speed_limit,
                spec.acceleration,
                spec.braking_limit,
                s.timebase,
            ).ticks
            length += e.length
        if index == 0 and start.rank > 0 and (services or turn):
            raise ModelError("New service/turn would reorder locked operations")
        steps.append(
            RouteStep(node, tuple(services), orientation, turn, edge_id, travel)
        )
        total += sum(t for _, t in services) + turn + travel
        if edge_id is not None:
            node = e.target
            vertices.append(node)
    if node != robot.parking or phase not in (P.IDLE, P.DELIVERED):
        raise ModelError("Incomplete geometric mission")
    # Every zone use must have a later buffer along this immutable route.
    for i, eid in enumerate(edges):
        for z in s.resource_map.zones:
            budget.consume()
            if eid in z.edges and not any(
                v in z.exit_buffers for v in vertices[i + 1 :]
            ):
                raise ModelError("Route has no exit buffer")
    return Route(rid, edges, tuple(vertices), tuple(steps), total, length)


def _make(context, robots, policy):
    data = (context.fingerprint, context.snapshot.catalog_version, policy, robots)
    return RouteCatalogs(
        context.fingerprint,
        context.snapshot.catalog_version,
        fingerprint(data),
        policy,
        robots,
    )


def generate_catalogs(snapshot, budget, k_max=8, context=None):
    try:
        with budget.measure("catalogs"):
            if type(k_max) is not int or k_max < 1:
                raise ModelError("k_max must be positive")
            c = context or prepare_context(snapshot, budget)
            if c.fingerprint != fingerprint(snapshot):
                raise ModelError("Stale planning context")
            catalogs = []
            for rid in c.active_ids:
                r = next(r for r in snapshot.robots if r.id == rid)
                st = c.start(rid).state
                q = next((q for q in snapshot.tasks if q.id == r.task_id), None)
                spec = next(
                    x for x in snapshot.specifications if x.id == r.specification_id
                )
                points = [st.vertex]
                if st.phase == P.PICKUP:
                    points.append(q.pickup)
                if st.phase in (P.PICKUP, P.LOADED):
                    points.append(q.delivery)
                points.append(r.parking)
                footprint = (
                    spec.length**2 + spec.width**2
                ).sqrt() / 2 + snapshot.resource_map.clearance
                allowed = set()
                for e in snapshot.graph.edges:
                    budget.consume()
                    if (
                        e.width >= spec.width + 2 * snapshot.resource_map.clearance
                        and all(
                            snapshot.graph.vertex(v).free_radius >= footprint
                            for v in (e.source, e.target)
                        )
                        and not any(
                            other.id != rid and e.target == other.parking
                            for other in snapshot.robots
                        )
                    ):
                        allowed.add(e.id)
                segments = [
                    path_alternatives(snapshot.graph, a, b, allowed, budget)
                    for a, b in zip(points, points[1:])
                ]
                found = {}
                for combo in product(*segments):
                    budget.charge("combinations")
                    edges = tuple(e for segment in combo for e in segment)
                    if edges in found:
                        continue
                    try:
                        route = compile_route(c, rid, edges, budget)
                    except ModelError:
                        continue
                    found[edges] = route
                routes = tuple(
                    sorted(
                        found.values(),
                        key=lambda p: (p.free_ticks, p.length, p.vertices, p.edges),
                    )[:k_max]
                )
                if not routes:
                    raise ModelError(f"No complete route for robot {rid}")
                catalogs.append(RobotCatalog(rid, routes))
            return CatalogResult(
                Status.VALID,
                _make(c, tuple(catalogs), "free-time,length,vertices,edges"),
            )
    except LimitReached as exc:
        return CatalogResult(Status.LIMIT, issues=issue(str(exc), "SEARCH_LIMIT"))
    except (ModelError, StopIteration) as exc:
        return CatalogResult(Status.INVALID_INPUT, issues=issue(str(exc)))


def explicit_catalogs(context, edge_routes, budget):
    """Validate an externally specified immutable ordering, e.g. the thesis example.\n    It is NOT the canonical generator; order_policy is persisted explicitly."""
    if set(edge_routes) != set(context.active_ids):
        raise ModelError("Catalog fleet mismatch")
    catalogs = []
    for rid in context.active_ids:
        sequences = tuple(tuple(es) for es in edge_routes[rid])
        if not sequences or len(set(sequences)) != len(sequences):
            raise ModelError("Empty/duplicate explicit routes")
        catalogs.append(
            RobotCatalog(
                rid, tuple(compile_route(context, rid, es, budget) for es in sequences)
            )
        )
    return _make(context, tuple(catalogs), "explicit-reference-order")


def verify_catalogs(context, catalogs, budget):
    from mhbo_warehouse.io.schemas import check_types

    check_types(catalogs, RouteCatalogs, budget)
    if (
        catalogs.snapshot_fingerprint != context.fingerprint
        or catalogs.catalog_version != context.snapshot.catalog_version
    ):
        return Status.CONTEXT_MISMATCH
    if tuple(c.robot_id for c in catalogs.robots) != context.active_ids:
        raise ModelError("Catalog robot coverage/order mismatch")
    for rc in catalogs.robots:
        if not rc.routes or len({r.edges for r in rc.routes}) != len(rc.routes):
            raise ModelError("Duplicate/empty routes")
        for r in rc.routes:
            if r != compile_route(context, rc.robot_id, r.edges, budget):
                raise ModelError("Invalid catalog route or annotations")
    if (
        _make(context, catalogs.robots, catalogs.order_policy).catalog_id
        != catalogs.catalog_id
    ):
        raise ModelError("Catalog digest mismatch")
    return Status.VALID

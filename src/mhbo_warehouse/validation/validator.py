"""Independent full-plan validation. Never repairs, schedules or mutates its input."""

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from mhbo_warehouse.domain.plans import FleetTemporalPlan, OperationKind as K
from mhbo_warehouse.domain.robots import BoundaryState, TaskPhase as P, RobotMode as M
from mhbo_warehouse.domain.snapshots import PlanningSnapshot
from mhbo_warehouse.errors import ModelError, LimitReached
from mhbo_warehouse.io.schemas import check_types
from mhbo_warehouse.motion.kinematics import (
    travel_profile,
    turn_profile,
    angle_delta,
    ANGLE_TOLERANCE,
    PI,
)
from mhbo_warehouse.resources.intervals import TimeInterval
from mhbo_warehouse.resources.reservations import ResourceReservation, ReservationTable
from mhbo_warehouse.resources.conflicts import find_conflicts
from .model import validate_snapshot
from .results import (
    ValidationResult,
    ValidationStatus as S,
    ValidationIssue,
    ValidationBudget,
    PlanMetrics,
)


class _Violation(Exception):
    def __init__(self, issue):
        self.issue = issue


def _validate(
    snapshot: PlanningSnapshot,
    plan: FleetTemporalPlan,
    budget: ValidationBudget | None = None,
    *,
    prefix_only=False,
) -> ValidationResult:
    """VALID is model admissibility only, never DAG_ADMISSIBLE or COMMITTED."""
    budget = budget if budget is not None else ValidationBudget()
    records = []
    delivery = {}
    parking = {}
    boundaries = []
    distance = Decimal(0)
    checking_locked = False

    def fail(code, message, robot=None, op=None, resource=None):
        if checking_locked:
            raise ModelError(f"Invalid confirmed prefix: {code}: {message}")
        raise _Violation(
            ValidationIssue(
                code,
                message,
                () if robot is None else (robot,),
                resource,
                None if op is None else op.start,
                None if op is None else op.end,
                () if op is None else (op.id,),
            )
        )

    def reserve(resource, owner, op, maneuver):
        interval = TimeInterval(op.start, op.end)
        if interval.empty:
            return
        budget.reserve()
        records.append(
            ResourceReservation(
                resource,
                "robot:" + owner,
                op.id,
                maneuver,
                interval,
                snapshot.resource_map.resource(resource).guard_ticks,
            )
        )

    try:
        validate_snapshot(snapshot, budget)
        check_types(plan, FleetTemporalPlan, budget)
        s = snapshot
        g = s.graph
        rm = s.resource_map
        if not plan.plan_id or plan.context_version < 0:
            raise ModelError("Invalid plan metadata")
        if plan.snapshot_id != s.id or plan.context_version != s.context_version:
            fail("CONTEXT_MISMATCH", "Plan belongs to another snapshot/version")
        ids = [r.robot_id for r in plan.robots]
        if len(ids) != len(set(ids)) or set(ids) != (
            {p.robot_id for p in s.locked_prefixes}
            if prefix_only
            else {r.id for r in s.robots}
        ):
            fail(
                "FLEET_COVERAGE",
                "Plan must cover every robot exactly once, including idle robots",
            )
        if plan.genotype is not None:
            gt = plan.genotype
            active = tuple(
                sorted(
                    r.id for r in s.robots if r.phase != P.IDLE or r.vertex != r.parking
                )
            )
            if (
                gt.robot_ids != active
                or len(gt.kappa) != len(active)
                or any(k < 1 for k in gt.kappa)
                or sorted(gt.pi) != list(active)
            ):
                fail(
                    "GENOTYPE_STRUCTURE",
                    "Invalid ID order, route-index or permutation metadata",
                )
        for rp in plan.robots:
            budget.consume()
            checking_locked = False
            robot = next(r for r in s.robots if r.id == rp.robot_id)
            spec = next(x for x in s.specifications if x.id == robot.specification_id)
            task = next((q for q in s.tasks if q.id == robot.task_id), None)
            prefix = next(
                (p for p in s.locked_prefixes if p.robot_id == robot.id), None
            )
            if prefix:
                if rp.operations[: len(prefix.operations)] != prefix.operations:
                    fail(
                        "LOCKED_PREFIX_CHANGED", "Confirmed operations differ", robot.id
                    )
                state = prefix.anchor
            else:
                state = BoundaryState(
                    s.now,
                    robot.vertex,
                    robot.orientation,
                    robot.phase,
                    robot.task_id,
                    robot.load,
                    robot.service_kind,
                    robot.service_remaining_ticks,
                )
            tick, node, orientation, phase, load = (
                state.tick,
                state.vertex,
                state.orientation,
                state.phase,
                state.load,
            )
            remaining_kind, remaining_ticks = (
                state.service_kind,
                state.service_remaining_ticks,
            )
            if state.task_id != robot.task_id or load != (
                task.mass if phase == P.LOADED and task else 0
            ):
                raise ModelError("Locked anchor load/phase mismatch")
            op_ids = [op.id for op in rp.operations]
            if (
                not rp.operations
                or len(set(op_ids)) != len(op_ids)
                or any(not i for i in op_ids)
            ):
                raise ModelError("Empty operations or duplicate/empty operation IDs")
            rank = 0
            parked = False
            actual_checked = not bool(prefix)
            for index, op in enumerate(rp.operations):
                checking_locked = bool(prefix and index < len(prefix.operations))
                budget.consume()
                if op.end is not None and op.end < op.start:
                    raise ModelError("Negative operation duration")
                if op.start != tick:
                    fail(
                        "TEMPORAL_GAP",
                        "Operations must be contiguous and ordered",
                        robot.id,
                        op,
                    )
                if op.start > s.horizon or (op.end is not None and op.end > s.horizon):
                    fail("HORIZON", "Mission/return exceeds TH", robot.id, op)
                if parked or (op.kind != K.PARK and op.end is None):
                    fail(
                        "TERMINAL_OPERATION",
                        "Only final parking may have infinite end",
                        robot.id,
                        op,
                    )
                if op.kind != K.MOVE and op.vertex != node:
                    fail(
                        "POSITION", "Stationary operation at wrong vertex", robot.id, op
                    )
                if op.kind == K.MOVE and (
                    op.vertex is not None
                    or op.task_id is not None
                    or op.target_orientation is not None
                ):
                    raise ModelError("MOVE has extraneous fields")
                if op.kind != K.MOVE and op.edge_id is not None:
                    raise ModelError("Stationary operation cannot name an edge")
                if op.kind not in (K.PICKUP, K.DELIVERY) and op.task_id is not None:
                    raise ModelError("Only service operations name tasks")
                if op.kind != K.TURN and op.target_orientation is not None:
                    raise ModelError("Only TURN has a target orientation")
                current_vertex = g.vertex(node)
                footprint = (spec.length**2 + spec.width**2).sqrt() / 2 + rm.clearance
                if footprint > current_vertex.free_radius:
                    fail(
                        "VERTEX_CLEARANCE",
                        "Robot swept envelope exceeds verified vertex disc",
                        robot.id,
                        op,
                    )
                if current_vertex.allowed_orientations and not any(
                    angle_delta(orientation, x) <= ANGLE_TOLERANCE
                    for x in current_vertex.allowed_orientations
                ):
                    fail("ORIENTATION", "Arrival orientation not allowed", robot.id, op)
                needed = task is not None and (
                    (phase == P.PICKUP and node == task.pickup)
                    or (phase == P.LOADED and node == task.delivery)
                )
                if needed and op.kind not in (K.PICKUP, K.DELIVERY):
                    fail(
                        "SERVICE_ORDER",
                        "Required service must start immediately on arrival",
                        robot.id,
                        op,
                    )
                old_phase, old_load = phase, load
                old_node, old_orientation = node, orientation
                motion = None
                if op.kind == K.MOVE:
                    edge = next((e for e in g.edges if e.id == op.edge_id), None)
                    if edge is None or edge.source != node:
                        fail(
                            "ROUTE_EDGE",
                            "Unknown edge or forbidden direction/disconnected route",
                            robot.id,
                            op,
                        )
                    if any(
                        r.id != robot.id and edge.target == r.parking for r in s.robots
                    ):
                        fail(
                            "FOREIGN_PARKING",
                            "Personal parking cannot be a foreign transit node",
                            robot.id,
                            op,
                        )
                    if edge.width < spec.width + 2 * rm.clearance:
                        fail(
                            "EDGE_CLEARANCE", "Robot is too wide for edge", robot.id, op
                        )
                    heading = g.heading(edge)
                    if angle_delta(orientation, heading) > ANGLE_TOLERANCE:
                        fail(
                            "TURN_REQUIRED",
                            "MOVE requires a preceding in-place turn",
                            robot.id,
                            op,
                        )
                    motion = travel_profile(
                        edge.length,
                        spec.max_speed,
                        edge.speed_limit,
                        spec.acceleration,
                        spec.braking_limit,
                        s.timebase,
                    )
                    if op.end - op.start != motion.ticks:
                        fail(
                            "MOVE_DURATION",
                            "MOVE duration differs from quantized normative profile",
                            robot.id,
                            op,
                        )
                    target_vertex = g.vertex(edge.target)
                    if footprint > target_vertex.free_radius:
                        fail(
                            "VERTEX_CLEARANCE",
                            "Destination cannot hold the whole robot",
                            robot.id,
                            op,
                        )
                    if target_vertex.allowed_orientations and not any(
                        angle_delta(heading, x) <= ANGLE_TOLERANCE
                        for x in target_vertex.allowed_orientations
                    ):
                        fail(
                            "ORIENTATION",
                            "Destination orientation not allowed",
                            robot.id,
                            op,
                        )
                    for resource in sorted(
                        set(rm.for_edge(edge.id))
                        | set(rm.for_vertex(node))
                        | set(rm.for_vertex(edge.target))
                    ):
                        reserve(resource, robot.id, op, "edge:" + edge.id)
                    if not prefix or index >= len(prefix.operations):
                        distance += edge.length
                    node, orientation, rank = edge.target, heading, 0
                else:
                    if op.kind in (K.PICKUP, K.DELIVERY):
                        if task is None or op.task_id != task.id or rank > 0:
                            fail(
                                "SERVICE_ORDER",
                                "Task mismatch or service after turn/wait",
                                robot.id,
                                op,
                            )
                        required_phase = P.PICKUP if op.kind == K.PICKUP else P.LOADED
                        expected_node = (
                            task.pickup if op.kind == K.PICKUP else task.delivery
                        )
                        if phase != required_phase or node != expected_node:
                            fail(
                                "TASK_ORDER",
                                "Pickup/delivery repeated, reversed or at wrong station",
                                robot.id,
                                op,
                            )
                        if op.start < task.release_tick:
                            fail(
                                "RELEASE_TIME",
                                "Service before request release",
                                robot.id,
                                op,
                            )
                        duration = s.timebase.duration_ticks(
                            task.pickup_seconds
                            if op.kind == K.PICKUP
                            else task.delivery_seconds
                        )
                        if remaining_kind is not None:
                            if (
                                remaining_kind != op.kind.value
                                or remaining_ticks > duration
                            ):
                                raise ModelError(
                                    "Invalid remaining service at boundary"
                                )
                            duration = remaining_ticks
                        if op.end - op.start != duration:
                            fail(
                                "SERVICE_DURATION",
                                "Wrong service duration",
                                robot.id,
                                op,
                            )
                        remaining_kind, remaining_ticks = None, 0
                        phase = P.LOADED if op.kind == K.PICKUP else P.DELIVERED
                        load = task.mass if op.kind == K.PICKUP else Decimal(0)
                        if load > spec.payload_capacity:
                            fail("PAYLOAD", "Load exceeds robot payload", robot.id, op)
                        if op.kind == K.DELIVERY:
                            delivery[task.id] = op.end
                    elif op.kind == K.TURN:
                        if rank > 0 or op.target_orientation is None:
                            fail(
                                "TURN_ORDER",
                                "Only one required turn before wait is permitted",
                                robot.id,
                                op,
                            )
                        future = next(
                            (x for x in rp.operations[index + 1 :] if x.kind == K.MOVE),
                            None,
                        )
                        if future is None and not (prefix_only and checking_locked):
                            fail(
                                "TURN_ORDER", "Unnecessary terminal turn", robot.id, op
                            )
                        edge = next(
                            (
                                e
                                for e in g.edges
                                if future is not None and e.id == future.edge_id
                            ),
                            None,
                        )
                        if not (prefix_only and future is None) and (
                            edge is None
                            or edge.source != node
                            or angle_delta(op.target_orientation, g.heading(edge))
                            > ANGLE_TOLERANCE
                        ):
                            fail(
                                "TURN_TARGET",
                                "Turn must align with the next outgoing edge",
                                robot.id,
                                op,
                            )
                        angle = angle_delta(orientation, op.target_orientation)
                        motion = turn_profile(
                            angle,
                            spec.angular_speed,
                            spec.angular_acceleration,
                            s.timebase,
                        )
                        if op.end - op.start != motion.ticks:
                            fail(
                                "TURN_DURATION",
                                "Wrong quantized turn duration",
                                robot.id,
                                op,
                            )
                        orientation = op.target_orientation
                        rank = 1
                    elif op.kind == K.WAIT:
                        if node not in rm.holding or any(
                            node in z.interior_vertices for z in rm.zones
                        ):
                            fail(
                                "WAIT_FORBIDDEN",
                                "Planned waiting is not allowed here",
                                robot.id,
                                op,
                            )
                        if op.end == op.start:
                            fail("EMPTY_WAIT", "Omit zero-duration WAIT", robot.id, op)
                        rank = 2
                    elif op.kind == K.PARK:
                        if (
                            index != len(rp.operations) - 1
                            or op.end is not None
                            or node != robot.parking
                        ):
                            fail(
                                "FINAL_PARKING",
                                "Return must end in unbounded personal parking",
                                robot.id,
                                op,
                            )
                        if phase not in (P.IDLE, P.DELIVERED):
                            fail(
                                "INCOMPLETE_TASK",
                                "Parking before delivery completion",
                                robot.id,
                                op,
                            )
                        parking[robot.id] = op.start
                        parked = True
                    else:
                        raise ModelError("Unknown operation kind")
                    maneuver = ("turn:" if op.kind == K.TURN else "node:") + old_node
                    for resource in rm.for_vertex(old_node):
                        reserve(resource, robot.id, op, maneuver)
                # Cross-check the observed state against the locked trajectory at now.
                if (
                    checking_locked
                    and op.start <= s.now
                    and (op.end is None or s.now < op.end)
                ):
                    (
                        expected_vertex,
                        expected_edge,
                        expected_distance,
                        expected_speed,
                    ) = old_node, None, Decimal(0), Decimal(0)
                    expected_orientation = old_orientation
                    expected_angular = Decimal(0)
                    expected_mode = M.STOPPED
                    service_kind = None
                    service_remaining = 0
                    if op.kind == K.MOVE:
                        expected_vertex, expected_edge = None, op.edge_id
                        expected_mode = M.MOVING
                        expected_distance, expected_speed, _ = motion.sample(
                            s.timebase.seconds(s.now - op.start)
                        )
                    elif op.kind == K.TURN:
                        swept, angular, _ = motion.sample(
                            s.timebase.seconds(s.now - op.start)
                        )
                        d = (op.target_orientation - old_orientation) % (2 * PI)
                        if d > PI:
                            d -= 2 * PI
                        if d < -PI:
                            d += 2 * PI
                        expected_orientation = old_orientation + (
                            swept if d >= 0 else -swept
                        )
                        expected_angular = angular if d >= 0 else -angular
                        expected_mode = M.TURNING
                    elif op.kind in (K.PICKUP, K.DELIVERY):
                        service_kind = op.kind.value
                        service_remaining = op.end - s.now
                        expected_mode = M.SERVICE
                    observed = (
                        robot.vertex == expected_vertex
                        and robot.edge_id == expected_edge
                        and abs(robot.edge_distance - expected_distance)
                        <= Decimal("1e-8")
                        and abs(robot.speed - expected_speed) <= Decimal("1e-8")
                        and angle_delta(robot.orientation, expected_orientation)
                        <= ANGLE_TOLERANCE
                        and abs(robot.angular_speed - expected_angular)
                        <= Decimal("1e-8")
                        and robot.mode == expected_mode
                        and robot.phase == old_phase
                        and robot.load == old_load
                        and robot.service_kind == service_kind
                        and robot.service_remaining_ticks == service_remaining
                    )
                    if not observed:
                        raise ModelError(
                            "Observed state is inconsistent with the locked trajectory at now"
                        )
                    actual_checked = True
                if prefix and index + 1 == len(prefix.operations):
                    if node not in rm.holding or op.kind == K.PARK:
                        raise ModelError(
                            "Locked prefix must end at a finite guaranteed holding boundary"
                        )
                    if op.end == s.now:
                        if (
                            robot.vertex != node
                            or robot.edge_id is not None
                            or robot.speed != 0
                            or robot.angular_speed != 0
                            or robot.edge_distance != 0
                            or robot.mode != M.STOPPED
                            or robot.service_kind is not None
                            or robot.service_remaining_ticks != 0
                            or robot.phase != phase
                            or robot.load != load
                            or angle_delta(robot.orientation, orientation)
                            > ANGLE_TOLERANCE
                        ):
                            raise ModelError("Actual state disagrees with prefix end")
                        actual_checked = True
                tick = op.end
            checking_locked = False
            if not actual_checked:
                raise ModelError("Locked prefix does not cover actual snapshot state")
            if prefix_only:
                boundaries.append(
                    (
                        robot.id,
                        BoundaryState(
                            tick,
                            node,
                            orientation,
                            phase,
                            robot.task_id,
                            load,
                            remaining_kind,
                            remaining_ticks,
                        ),
                        rank,
                    )
                )
            if not parked and not prefix_only:
                fail(
                    "FINAL_PARKING",
                    "Missing return/indefinite physical parking",
                    robot.id,
                )
            if remaining_kind is not None:
                fail(
                    "INCOMPLETE_SERVICE",
                    "Remaining service was not performed",
                    robot.id,
                )
            # Each entry into every zone must have a complete no-wait path to a declared buffer.
            for i, op in enumerate(rp.operations):
                if op.kind != K.MOVE:
                    continue
                for zone in rm.zones:
                    budget.consume()
                    if op.edge_id not in zone.edges:
                        continue
                    found = False
                    for later in rp.operations[i:]:
                        budget.consume()
                        if later.kind == K.MOVE:
                            target = g.edge(later.edge_id).target
                            if target in zone.exit_buffers:
                                found = True
                                break
                        elif later.kind in (K.WAIT, K.PARK):
                            break
                    if not found:
                        fail(
                            "ZONE_EXIT_BUFFER",
                            "Zone traversal has no continuous reserved exit to a buffer",
                            robot.id,
                            op,
                            zone.resource_id,
                        )
        for ext in s.external_reservations:
            budget.reserve()
            records.append(ext)
        conflicts = find_conflicts(ReservationTable(tuple(records)), rm, budget)
        if conflicts:
            return ValidationResult(
                S.FAILED,
                conflicts,
                budget.checks,
                len(records),
                reservations=ReservationTable(tuple(records)),
            )
        if prefix_only:
            return PrefixValidationResult(
                "PREFIX_CHECKED",
                (),
                tuple(boundaries),
                ReservationTable(tuple(records)),
                tuple(sorted(delivery.items())),
            )
        active = {a.task_id for a in s.assignments}
        if not active <= delivery.keys():
            fail("INCOMPLETE_TASK", "Not all active deliveries complete")
        mean = (
            (
                sum(
                    (
                        Fraction(s.timebase.seconds(delivery[q.id] - q.release_tick))
                        for q in s.tasks
                        if q.id in active
                    ),
                    Fraction(0),
                )
                / len(active)
            )
            if active
            else None
        )
        metrics = PlanMetrics(
            mean,
            distance,
            tuple(sorted(delivery.items())),
            tuple(sorted(parking.items())),
        )
        return ValidationResult(
            S.VALID,
            (),
            budget.checks,
            len(records),
            metrics,
            ReservationTable(tuple(records)),
        )
    except _Violation as exc:
        return ValidationResult(S.FAILED, (exc.issue,), budget.checks, len(records))
    except ModelError as exc:
        return ValidationResult(
            S.INVALID_INPUT,
            (ValidationIssue("INVALID_INPUT", str(exc)),),
            budget.checks,
            len(records),
        )
    except LimitReached as exc:
        return ValidationResult(
            S.LIMIT,
            (ValidationIssue("SEARCH_LIMIT", str(exc)),),
            budget.checks,
            len(records),
        )


@dataclass(frozen=True, slots=True)
class PrefixValidationResult:
    status: str
    issues: tuple
    boundaries: tuple = ()
    reservations: ReservationTable = ReservationTable()
    delivery_ticks: tuple = ()


def validate(snapshot, plan, budget=None):
    """Independent complete-plan validation; never accepts a partial plan."""
    return _validate(snapshot, plan, budget)


def validate_prefixes(snapshot, budget):
    """Replay ONLY immutable commitments. PREFIX_CHECKED is never fleet VALID.

    Reuses the independent replay, including actual-state consistency. The
    internal mode has no public CLI flag and returns no objective/plan.
    """
    from mhbo_warehouse.domain.plans import RobotTemporalPlan

    plan = FleetTemporalPlan(
        snapshot.id,
        snapshot.context_version,
        "prefix-check",
        tuple(
            RobotTemporalPlan(p.robot_id, p.operations)
            for p in snapshot.locked_prefixes
        ),
    )
    result = _validate(snapshot, plan, budget, prefix_only=True)
    if isinstance(result, PrefixValidationResult):
        return result
    return PrefixValidationResult(result.status.value, result.issues)

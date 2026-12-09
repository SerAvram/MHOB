"""Validated immutable planning context; identity includes all snapshot content."""

from dataclasses import dataclass
from hashlib import sha256
import json
from mhbo_warehouse.domain.snapshots import PlanningSnapshot
from mhbo_warehouse.domain.robots import BoundaryState, TaskPhase
from mhbo_warehouse.domain.immutable import ImmutableRecord
from mhbo_warehouse.domain.plans import OperationKind as K, ResourceOperation as O
from mhbo_warehouse.errors import ModelError, LimitReached
from mhbo_warehouse.io.schemas import encode
from mhbo_warehouse.resources.reservations import ReservationTable, ResourceReservation
from mhbo_warehouse.resources.intervals import TimeInterval
from mhbo_warehouse.resources.conflicts import find_conflicts
from mhbo_warehouse.validation.validator import validate_prefixes


def fingerprint(value):
    return sha256(
        json.dumps(
            encode(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class Start(ImmutableRecord):
    robot_id: str
    state: BoundaryState
    rank: int = 0
    delivery_tick: int | None = None


@dataclass(frozen=True, slots=True)
class PlanningContext(ImmutableRecord):
    snapshot: PlanningSnapshot
    fingerprint: str
    starts: tuple[Start, ...]
    active_ids: tuple[str, ...]
    permanent: ReservationTable

    def start(self, rid):
        return next(x for x in self.starts if x.robot_id == rid)


def claims(s, rid, operations, budget):
    """Planner-side expansion. VALIDATE independently reconstructs these later."""
    records = []
    for op in operations:
        budget.consume()
        nominal = TimeInterval(op.start, op.end)
        if nominal.empty:
            continue
        if op.kind == K.MOVE:
            e = s.graph.edge(op.edge_id)
            resources = (
                set(s.resource_map.for_edge(e.id))
                | set(s.resource_map.for_vertex(e.source))
                | set(s.resource_map.for_vertex(e.target))
            )
            maneuver = "edge:" + e.id
        else:
            resources = s.resource_map.for_vertex(op.vertex)
            maneuver = ("turn:" if op.kind == K.TURN else "node:") + op.vertex
        for resource in sorted(resources):
            budget.reserve()
            records.append(
                ResourceReservation(
                    resource,
                    "robot:" + rid,
                    op.id,
                    maneuver,
                    nominal,
                    s.resource_map.resource(resource).guard_ticks,
                )
            )
    return tuple(records)


def prepare_context(s, budget):
    with budget.measure("context"):
        budget.charge("validations")
        budget.counts["prefix_validations"] = (
            budget.counts.get("prefix_validations", 0) + 1
        )
        result = validate_prefixes(s, budget)
        if result.status == "SEARCH_LIMIT":
            raise LimitReached(result.issues[0].message)
        if result.status != "PREFIX_CHECKED":
            raise ModelError(str(result.issues))
        boundaries = {rid: (state, rank) for rid, state, rank in result.boundaries}
        delivery = dict(result.delivery_ticks)
        starts = []
        active = []
        records = list(result.reservations.reservations)
        for r in sorted(s.robots, key=lambda x: x.id):
            budget.consume()
            state, rank = boundaries.get(
                r.id,
                (
                    BoundaryState(
                        s.now,
                        r.vertex,
                        r.orientation,
                        r.phase,
                        r.task_id,
                        r.load,
                        r.service_kind,
                        r.service_remaining_ticks,
                    ),
                    0,
                ),
            )
            if state.vertex not in s.resource_map.holding:
                raise ModelError(
                    "Planning boundary must be a guaranteed holding vertex"
                )
            starts.append(Start(r.id, state, rank, delivery.get(r.task_id)))
            # Same metadata convention as stage 3A; includes return-only robots.
            if r.phase != TaskPhase.IDLE or r.vertex != r.parking:
                active.append(r.id)
            else:
                records.extend(
                    claims(
                        s,
                        r.id,
                        (O("idle-park", K.PARK, state.tick, None, vertex=r.parking),),
                        budget,
                    )
                )
        conflicts = find_conflicts(
            ReservationTable(tuple(records)), s.resource_map, budget
        )
        if conflicts:
            raise ModelError("Incompatible permanent commitments: " + str(conflicts[0]))
        return PlanningContext(
            s,
            fingerprint(s),
            tuple(starts),
            tuple(active),
            ReservationTable(tuple(records)),
        )

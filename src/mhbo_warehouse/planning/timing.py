"""Finite arrival-label reference search. No unproved earlier-arrival dominance."""

from dataclasses import dataclass
from heapq import heappush, heappop
from mhbo_warehouse.domain.plans import (
    OperationKind as K,
    ResourceOperation as O,
    RobotTemporalPlan,
)
from mhbo_warehouse.errors import ModelError, LimitReached
from .budgets import DecoderLimits
from .context import claims
from .safe_intervals import Availability
from .results import Status, TimingResult, issue


@dataclass(frozen=True, slots=True)
class Label:
    visit: int
    arrival: int
    operations: tuple
    departures: tuple[int, ...]
    delivery: int | None
    pending_zones: frozenset[str]


def timing(context, route, table, budget, limits=DecoderLimits()):
    """Full suffix or explicit failure. The fixed route determines phase/orientation."""
    heap = []
    owned = 0
    try:
        budget.charge("timing_calls")
        with (
            budget.measure("timing"),
            budget.scope(
                labels=limits.timing_labels, alternatives=limits.timing_alternatives
            ),
        ):
            s = context.snapshot
            rid = route.robot_id
            start = context.start(rid)
            if route.vertices[0] != start.state.vertex:
                raise ModelError("Route/start mismatch")
            if start.state.tick + route.free_ticks > s.horizon:
                return TimingResult(
                    Status.HORIZON,
                    issues=issue("Free completion exceeds horizon", "HORIZON_EXCEEDED"),
                )
            prefix = next(
                (p.operations for p in s.locked_prefixes if p.robot_id == rid), ()
            )
            prefix_ids = {o.id for o in prefix}
            id_prefix = "d0:"
            while any(x.startswith(id_prefix) for x in prefix_ids):
                id_prefix = "_" + id_prefix

            def op(index, kind, a, b, **kwargs):
                return O(f"{id_prefix}{index}:{kind.value}", kind, a, b, **kwargs)

            availability = Availability(table, s.resource_map, "robot:" + rid, budget)
            serial = 0
            # Experimental exact-state coalescing, ONLY outside active zones.
            # Compare equal (step, arrival, delivery) with lexicographic
            # departure-history preference; never apply earlier-arrival dominance.
            exact_prefix = {}

            def state(label):
                if label.pending_zones:
                    return None
                return (label.visit, label.arrival, label.delivery)

            def key(label):
                return (
                    label.arrival,
                    -1 if label.delivery is None else label.delivery,
                    label.departures,
                )

            def push(label):
                nonlocal serial, owned
                identifier = state(label)
                if identifier is not None:
                    old = exact_prefix.get(identifier)
                    if old is not None and old <= label.departures:
                        budget.counts['exact_state_deduplications'] = budget.counts.get('exact_state_deduplications', 0) + 1
                        return
                    exact_prefix[identifier] = label.departures
                budget.acquire()
                owned += 1
                serial += 1
                heappush(heap, (*key(label), serial, label))

            push(Label(0, start.state.tick, (), (), start.delivery_tick, frozenset()))
            tail = [0] * (len(route.steps) + 1)
            for i in range(len(route.steps) - 1, -1, -1):
                st = route.steps[i]
                tail[i] = (
                    tail[i + 1]
                    + sum(t for _, t in st.services)
                    + st.turn_ticks
                    + st.travel_ticks
                )
            best = None
            bestkey = None
            witness = None
            while heap:
                if bestkey is not None and heap[0][0] > bestkey[0]:
                    break
                budget.charge("labels")
                *_, label = heappop(heap)
                # Popped label stays charged as live while expanded.
                try:
                    identifier = state(label)
                    if identifier is not None and exact_prefix[identifier] != label.departures:
                        continue
                    i = label.visit
                    step = route.steps[i]
                    ready = label.arrival
                    parts = []
                    delivered = label.delivery
                    task_id = start.state.task_id
                    for kind, duration in step.services:
                        k = K(kind)
                        parts.append(
                            op(
                                i,
                                k,
                                ready,
                                ready + duration,
                                vertex=step.vertex,
                                task_id=task_id,
                            )
                        )
                        ready += duration
                        if k == K.DELIVERY:
                            delivered = ready
                    if step.turn_ticks:
                        parts.append(
                            op(
                                i,
                                K.TURN,
                                ready,
                                ready + step.turn_ticks,
                                vertex=step.vertex,
                                target_orientation=step.orientation,
                            )
                        )
                        ready += step.turn_ticks
                    if step.edge_id is None:
                        if label.pending_zones:
                            continue
                        if ready > s.horizon:
                            continue
                        park = op(i, K.PARK, ready, None, vertex=step.vertex)
                        candidate = tuple(parts) + (park,)
                        budget.charge("alternatives")
                        bad = availability.check(claims(s, rid, candidate, budget))
                        if bad:
                            witness = bad
                            continue
                        terminal = (
                            ready,
                            -1 if delivered is None else delivered,
                            label.departures,
                        )
                        if bestkey is None or terminal < bestkey:
                            bestkey = terminal
                            best = prefix + label.operations + candidate
                        continue
                    maximum = s.horizon - step.travel_ticks - tail[i + 1]
                    if bestkey is not None:
                        maximum = min(
                            maximum, bestkey[0] - step.travel_ticks - tail[i + 1]
                        )
                    wait_allowed = (
                        step.vertex in s.resource_map.holding
                        and not label.pending_zones
                        and not any(
                            step.vertex in z.interior_vertices
                            for z in s.resource_map.zones
                        )
                    )
                    departures = (
                        range(ready, maximum + 1)
                        if wait_allowed
                        else ((ready,) if ready <= maximum else ())
                    )
                    for departure in departures:
                        budget.charge("alternatives")
                        addition = list(parts)
                        if departure > ready:
                            addition.append(
                                op(i, K.WAIT, ready, departure, vertex=step.vertex)
                            )
                        arrival = departure + step.travel_ticks
                        addition.append(
                            op(i, K.MOVE, departure, arrival, edge_id=step.edge_id)
                        )
                        bad = availability.check(
                            claims(s, rid, tuple(addition), budget)
                        )
                        if bad:
                            witness = bad
                            continue
                        pending = set(label.pending_zones)
                        for zone in s.resource_map.zones:
                            budget.consume()
                            if step.edge_id in zone.edges:
                                pending.add(zone.id)
                            if route.vertices[i + 1] in zone.exit_buffers:
                                pending.discard(zone.id)
                        push(
                            Label(
                                i + 1,
                                arrival,
                                label.operations + tuple(addition),
                                label.departures + (departure,),
                                delivered,
                                frozenset(pending),
                            )
                        )
                finally:
                    budget.release()
                    owned -= 1
            if best is not None:
                return TimingResult(Status.VALID, RobotTemporalPlan(rid, best))
            blocker = next(
                (
                    o[6:]
                    for o in (witness.robots if witness else ())
                    if o.startswith("robot:") and o != "robot:" + rid
                ),
                None,
            )
            return TimingResult(
                Status.INFEASIBLE,
                issues=(witness,)
                if witness
                else issue("Finite timing tree exhausted", "INFEASIBLE_DECODE"),
                blocker=blocker,
            )
    except LimitReached as exc:
        return TimingResult(Status.LIMIT, issues=issue(str(exc), "SEARCH_LIMIT"))
    except (ModelError, StopIteration) as exc:
        return TimingResult(Status.INVALID_INPUT, issues=issue(str(exc)))
    finally:
        if owned:
            budget.release(owned)

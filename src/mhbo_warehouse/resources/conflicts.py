"""Conflict checks over reconstructed reservations (distinct-owner capacity)."""

from collections import defaultdict
from .intervals import union
from .reservations import ReservationTable
from .model import WarehouseResourceMap


def find_conflicts(table: ReservationTable, resource_map: WarehouseResourceMap, budget):
    # Imports kept here to avoid making the resource data layer depend on validation.
    from mhbo_warehouse.validation.results import ValidationIssue

    issues = []
    grouped = defaultdict(lambda: defaultdict(list))
    for r in table.reservations:
        budget.consume()
        grouped[r.resource_id][r.owner].append(r.protected)
    for resource_id, owners in sorted(grouped.items()):
        events = defaultdict(lambda: [set(), set()])
        for owner, intervals in sorted(owners.items()):
            for interval in union(tuple(intervals)):
                budget.consume()
                events[interval.start][1].add(owner)
                if interval.end is not None:
                    events[interval.end][0].add(owner)
        ticks = sorted(events)
        active = set()
        for index, tick in enumerate(ticks):
            budget.consume()
            released, entered = events[tick]
            active.difference_update(released)
            active.update(entered)
            if len(active) > resource_map.resource(resource_id).capacity:
                end = ticks[index + 1] if index + 1 < len(ticks) else None
                issues.append(
                    ValidationIssue(
                        "CAPACITY",
                        "Distinct owners exceed resource capacity",
                        tuple(sorted(active)),
                        resource_id,
                        tick,
                        end,
                    )
                )
    incompatible = {frozenset(x) for x in resource_map.incompatible}
    # Pairwise geometry is independent of capacity, including different resources.
    entries = table.reservations
    seen = set()
    for i, left in enumerate(entries):
        for j in range(i + 1, len(entries)):
            budget.consume()
            right = entries[j]
            key = (left.owner, left.operation_id, right.owner, right.operation_id)
            if left.owner == right.owner or key in seen:
                continue
            if frozenset((left.maneuver, right.maneuver)) in incompatible:
                overlap = left.protected.intersection(right.protected)
                if overlap:
                    seen.add(key)
                    issues.append(
                        ValidationIssue(
                            "GEOMETRY_CONFLICT",
                            "Incompatible swept maneuvers overlap",
                            (left.owner, right.owner),
                            left.resource_id
                            if left.resource_id == right.resource_id
                            else None,
                            overlap.start,
                            overlap.end,
                            (left.operation_id, right.operation_id),
                        )
                    )
    return tuple(issues)

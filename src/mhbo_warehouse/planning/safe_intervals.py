"""Exact event-sweep availability; guards are applied once to the new nominal use."""

from collections import defaultdict
from mhbo_warehouse.resources.intervals import TimeInterval, union
from mhbo_warehouse.validation.results import ValidationIssue


class Availability:
    def __init__(self, table, resource_map, owner, budget):
        self.table = table
        self.map = resource_map
        self.owner = owner
        self.budget = budget
        self.cache = {}
        self.by_resource = defaultdict(list)
        self.by_maneuver = defaultdict(list)
        for r in table.reservations:
            budget.consume()
            if r.owner != owner:
                self.by_resource[r.resource_id].append(r)
                self.by_maneuver[r.maneuver].append(r)
        self.gamma = defaultdict(set)
        for a, b in resource_map.incompatible:
            budget.consume()
            self.gamma[a].add(b)
            self.gamma[b].add(a)

    def blocked(self, resource, maneuver):
        key = (resource, maneuver)
        if key in self.cache:
            self.budget.consume()
            return self.cache[key]
        groups = defaultdict(list)
        for r in self.by_resource[resource]:
            self.budget.consume()
            groups[r.owner].append(r.protected)
        events = defaultdict(lambda: [set(), set()])
        for owner, intervals in sorted(groups.items()):
            for x in union(tuple(intervals)):
                self.budget.consume()
                events[x.start][1].add(owner)
                if x.end is not None:
                    events[x.end][0].add(owner)
        active = set()
        blocked = []
        ticks = sorted(events)
        for i, t in enumerate(ticks):
            self.budget.consume()
            active.difference_update(events[t][0])
            active.update(events[t][1])
            if len(active) >= self.map.resource(resource).capacity:
                blocked.append(
                    TimeInterval(t, ticks[i + 1] if i + 1 < len(ticks) else None)
                )
        for other in sorted(self.gamma[maneuver]):
            for r in self.by_maneuver[other]:
                self.budget.consume()
                blocked.append(r.protected)
        answer = union(tuple(blocked))
        self.cache[key] = answer
        return answer

    def intervals(self, resource, maneuver, start, end):
        """Maximal protected-time safe intervals in [start,end), end may be None."""
        cursor = start
        result = []
        for block in self.blocked(resource, maneuver):
            self.budget.consume()
            if block.end is not None and block.end <= cursor:
                continue
            if end is not None and block.start >= end:
                break
            if block.start > cursor:
                result.append(
                    TimeInterval(
                        cursor,
                        min(block.start, end) if end is not None else block.start,
                    )
                )
            if block.end is None:
                return tuple(result)
            cursor = max(cursor, block.end)
            if end is not None and cursor >= end:
                return tuple(result)
        if end is None or cursor < end:
            result.append(TimeInterval(cursor, end))
        return tuple(result)

    def check(self, records):
        for r in records:
            self.budget.consume()
            for block in self.blocked(r.resource_id, r.maneuver):
                self.budget.consume()
                overlap = r.protected.intersection(block)
                if overlap:
                    witnesses = []
                    for old in self.table.reservations:
                        self.budget.consume()
                        if (
                            old.owner != self.owner
                            and old.protected.overlaps(r.protected)
                            and (
                                old.resource_id == r.resource_id
                                or old.maneuver in self.gamma[r.maneuver]
                            )
                        ):
                            witnesses.append(old)
                    owners = tuple(sorted({x.owner for x in witnesses} | {self.owner}))
                    ids = tuple(
                        sorted({x.operation_id for x in witnesses} | {r.operation_id})
                    )
                    return ValidationIssue(
                        "RESOURCE_BLOCKED",
                        "Protected operation exceeds capacity or intersects incompatible maneuver",
                        owners,
                        r.resource_id,
                        overlap.start,
                        overlap.end,
                        ids,
                    )
        return None

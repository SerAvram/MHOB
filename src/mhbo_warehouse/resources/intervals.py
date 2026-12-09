"""Half-open integer intervals; None is +infinity, not the planning horizon."""

from dataclasses import dataclass
from mhbo_warehouse.motion.timebase import integer
from mhbo_warehouse.errors import ModelError


@dataclass(frozen=True, slots=True)
class TimeInterval:
    start: int
    end: int | None

    def __post_init__(self):
        integer(self.start)
        if self.end is not None and integer(self.end) < self.start:
            raise ModelError("Interval end precedes start")

    @property
    def empty(self) -> bool:
        return self.end == self.start

    def overlaps(self, other: "TimeInterval") -> bool:
        return (
            not self.empty
            and not other.empty
            and (other.end is None or self.start < other.end)
            and (self.end is None or other.start < self.end)
        )

    def intersection(self, other: "TimeInterval") -> "TimeInterval | None":
        if not self.overlaps(other):
            return None
        ends = [x for x in (self.end, other.end) if x is not None]
        return TimeInterval(max(self.start, other.start), min(ends) if ends else None)

    def protected(self, guard: int) -> "TimeInterval":
        if integer(guard, "guard") < 0:
            raise ModelError("Negative guard")
        if self.empty:
            return self
        return TimeInterval(
            self.start - guard, None if self.end is None else self.end + guard
        )


def union(intervals: tuple[TimeInterval, ...]) -> tuple[TimeInterval, ...]:
    result: list[TimeInterval] = []
    for item in sorted((x for x in intervals if not x.empty), key=lambda x: x.start):
        if not result:
            result.append(item)
        elif result[-1].end is None:
            break
        elif item.start <= result[-1].end:
            last = result.pop()
            result.append(
                TimeInterval(
                    last.start, None if item.end is None else max(last.end, item.end)
                )
            )
        else:
            result.append(item)
    return tuple(result)

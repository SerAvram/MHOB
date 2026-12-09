from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from decimal import Decimal
from time import monotonic
from mhbo_warehouse.errors import ModelError, LimitReached
from mhbo_warehouse.resources.reservations import ReservationTable


class ValidationStatus(StrEnum):
    VALID = "VALID"
    FAILED = "VALIDATION_FAILED"
    INVALID_INPUT = "INVALID_INPUT"
    LIMIT = "SEARCH_LIMIT"


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: str
    message: str
    robots: tuple[str, ...] = ()
    resource_id: str | None = None
    start: int | None = None
    end: int | None = None
    operation_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PlanMetrics:
    mean_flow_seconds: Fraction | None
    remaining_distance_m: Decimal
    delivery_ticks: tuple[tuple[str, int], ...]
    parking_ticks: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class ValidationResult:
    status: ValidationStatus
    issues: tuple[ValidationIssue, ...]
    checks: int
    reservation_count: int
    metrics: PlanMetrics | None = None
    reservations: ReservationTable = ReservationTable()


@dataclass(slots=True)
class ValidationBudget:
    """Caller-owned shared counter; may be reused inside future EVAL budgets."""

    max_checks: int = 1_000_000
    max_reservations: int = 100_000
    deadline: float | None = None  # monotonic wall clock only
    checks: int = 0
    reservations: int = 0

    def __post_init__(self):
        for x in (
            self.max_checks,
            self.max_reservations,
            self.checks,
            self.reservations,
        ):
            if type(x) is not int or x < 0:
                raise ModelError("Budget counts must be non-negative integers")
        if self.deadline is not None:
            import math

            if (
                isinstance(self.deadline, bool)
                or not isinstance(self.deadline, (int, float))
                or not math.isfinite(self.deadline)
            ):
                raise ModelError("Invalid monotonic deadline")

    def consume(self, amount: int = 1):
        if self.deadline is not None and monotonic() >= self.deadline:
            raise LimitReached("Validation wall-clock deadline reached")
        if self.checks + amount > self.max_checks:
            raise LimitReached("Validation check budget reached")
        self.checks += amount

    def reserve(self):
        self.consume()
        if self.reservations >= self.max_reservations:
            raise LimitReached("Validation reservation budget reached")
        self.reservations += 1

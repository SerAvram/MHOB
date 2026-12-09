from dataclasses import dataclass
from enum import StrEnum
from mhbo_warehouse.domain.plans import FleetTemporalPlan, Genotype, RobotTemporalPlan
from mhbo_warehouse.validation.results import ValidationIssue, PlanMetrics


class Status(StrEnum):
    VALID = "VALID"
    INVALID_INPUT = "INVALID_INPUT"
    CONTEXT_MISMATCH = "CONTEXT_MISMATCH"
    INVALID_GENOTYPE = "INVALID_GENOTYPE"
    INFEASIBLE = "INFEASIBLE_DECODE"
    HORIZON = "HORIZON_EXCEEDED"
    LIMIT = "SEARCH_LIMIT"
    VALIDATION_FAILED = "VALIDATION_FAILED"


@dataclass(frozen=True, slots=True)
class DecodeResult:
    status: Status
    plan: FleetTemporalPlan | None = None
    genotype: Genotype | None = None
    metrics: PlanMetrics | None = None
    issues: tuple[ValidationIssue, ...] = ()
    failed_robot: str | None = None
    blocker: str | None = None
    feasibility_only: bool = False


@dataclass(frozen=True, slots=True)
class TimingResult:
    status: Status
    plan: RobotTemporalPlan | None = None
    issues: tuple[ValidationIssue, ...] = ()
    blocker: str | None = None


def issue(message, code="INVALID_INPUT"):
    return (ValidationIssue(code, message),)

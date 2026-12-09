"""Shared paid evaluation, logging, repair observation and immediate elite offer."""

from time import monotonic
from mhbo_warehouse.planning.evaluation import evaluate
from mhbo_warehouse.planning.repair import bounded_repair
from mhbo_warehouse.planning.results import Status
from .population import Individual


class EvaluationAbort(Exception):
    def __init__(self, reason, status=None):
        self.reason = reason
        self.status = status


class EvaluationSession:
    def __init__(
        self,
        snapshot,
        catalogs,
        budget,
        limits,
        archive,
        *,
        evaluator=evaluate,
        repairer=bounded_repair,
    ):
        self.evaluator = evaluator
        self.repairer = repairer
        self.snapshot = snapshot
        self.catalogs = catalogs
        self.budget = budget
        self.limits = limits
        self.archive = archive
        self.log = []
        self.seen = set()

    def record(self, x, result, phase, seconds=None):
        duplicate = x in self.seen
        self.seen.add(x)
        if duplicate:
            self.bump("repeated_genotypes")
        individual = None
        if result.status == Status.VALID and not result.feasibility_only:
            individual = Individual.from_result(
                result, self.catalogs, self.budget.value("evals")
            )
            self.archive.offer(individual)
        self.log.append(
            dict(
                index=self.budget.value("evals"),
                phase=phase,
                genotype=x,
                status=result.status.value,
                duplicate=duplicate,
                seconds=seconds,
                quality=individual.quality if individual else None,
                issues=result.issues,
            )
        )
        return individual

    def bump(self, key, amount=1):
        self.budget.counts[key] = self.budget.counts.get(key, 0) + amount

    def run(self, x, phase, repair=0):
        before = self.budget.value("evals")
        begin = monotonic()
        with self.budget.measure("eval"):
            result = self.evaluator(
                self.snapshot, self.catalogs, x, self.budget, self.limits
            )
        record = None
        if self.budget.value("evals") > before:
            record = self.record(x, result, phase, monotonic() - begin)
        self.check_result(result)
        if result.status != Status.VALID and repair:
            repaired = []

            def observed(y, r):
                record = self.record(y, r, phase + ":repair")
                if record is not None:
                    repaired.append(record)

            with self.budget.measure("repair"):
                result = self.repairer(
                    self.snapshot,
                    self.catalogs,
                    x,
                    result,
                    self.budget,
                    repair,
                    self.limits,
                    on_evaluation=observed,
                )
            self.check_result(result)
            if repaired:
                record = repaired[-1]
        return record, result

    @staticmethod
    def check_result(result):
        if result.status == Status.LIMIT:
            raise EvaluationAbort(
                result.issues[0].message if result.issues else "SEARCH_LIMIT"
            )
        if result.status in (
            Status.INVALID_INPUT,
            Status.CONTEXT_MISMATCH,
            Status.INVALID_GENOTYPE,
            Status.VALIDATION_FAILED,
        ):
            raise EvaluationAbort(
                result.issues[0].message if result.issues else result.status.value,
                result.status.value,
            )

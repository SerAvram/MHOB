"""Future optimizer entry point. D0 only; no cache or fictitious DP branch."""

from .decoder_d0 import decode_d0
from .budgets import DecoderLimits
from .results import DecodeResult, Status, issue
from mhbo_warehouse.errors import LimitReached


def evaluate(snapshot, catalogs, genotype, budget, limits=DecoderLimits()):
    try:
        budget.charge("evals")
    except LimitReached as exc:
        return DecodeResult(Status.LIMIT, issues=issue(str(exc), "SEARCH_LIMIT"))
    result = decode_d0(snapshot, catalogs, genotype, budget, limits)
    budget.counts["misses"] = budget.counts.get("misses", 0) + 1
    key = (
        "valid"
        if result.status == Status.VALID
        else "cut"
        if result.status == Status.LIMIT
        else "fail"
    )
    budget.counts[key] = budget.counts.get(key, 0) + 1
    return result

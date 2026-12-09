"""One global budget with nested caps; no child receives fresh credits."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from time import monotonic
from mhbo_warehouse.validation.results import ValidationBudget
from mhbo_warehouse.errors import ModelError, LimitReached


@dataclass(frozen=True, slots=True)
class SearchLimits:
    evals: int = 100
    decodes: int = 100
    timing_calls: int = 1000
    labels: int = 100_000
    live_labels: int = 100_000
    alternatives: int = 1_000_000
    route_searches: int = 10_000
    route_expansions: int = 100_000
    combinations: int = 100_000
    repairs: int = 100
    validations: int = 1000

    def __post_init__(self):
        for name in self.__dataclass_fields__:
            x = getattr(self, name)
            if type(x) is not int or x < 0:
                raise ModelError(f"Invalid limit {name}")


@dataclass(slots=True)
class SearchBudget(ValidationBudget):
    limits: SearchLimits = field(default_factory=SearchLimits)
    counts: dict[str, int] = field(default_factory=dict)
    live: int = 0
    peak_live: int = 0
    interruptions: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    _scopes: list = field(default_factory=list, repr=False)
    _started: float = field(default_factory=monotonic, repr=False)

    def value(self, key):
        return (
            self.checks
            if key == "checks"
            else self.reservations
            if key == "reservations"
            else self.counts.get(key, 0)
        )

    def _stop(self, reason):
        self.interruptions.append(reason)
        raise LimitReached(reason)

    def _check(self, key, amount, maximum):
        if self.deadline is not None and monotonic() >= self.deadline:
            self._stop("wall-clock deadline")
        if self.value(key) + amount > maximum:
            self._stop(f"global {key} limit")
        for caps, start in self._scopes:
            if key in caps and self.value(key) + amount - start[key] > caps[key]:
                self._stop(f"local {key} limit")

    def consume(self, amount=1):
        if type(amount) is not int or amount < 0:
            raise ModelError("Invalid budget debit")
        self._check("checks", amount, self.max_checks)
        self.checks += amount

    def reserve(self):
        self._check("reservations", 1, self.max_reservations)
        self.consume()
        self.reservations += 1

    def charge(self, key, amount=1):
        if (
            type(amount) is not int
            or amount < 0
            or key not in self.limits.__dataclass_fields__
            or key == "live_labels"
        ):
            raise ModelError("Invalid search debit")
        self._check(key, amount, getattr(self.limits, key))
        self.counts[key] = self.value(key) + amount

    def acquire(self):
        self.consume(0)
        if self.live >= self.limits.live_labels:
            self._stop("live-label memory limit")
        self.live += 1
        self.peak_live = max(self.peak_live, self.live)

    def release(self, count=1):
        if count > self.live or count < 0:
            raise ModelError("Invalid label release")
        self.live -= count

    @contextmanager
    def scope(self, **caps):
        for key, value in caps.items():
            if (
                key
                not in ("checks", "reservations")
                + tuple(self.limits.__dataclass_fields__)
                or key == "live_labels"
                or type(value) is not int
                or value < 0
            ):
                raise ModelError("Invalid nested cap")
        entry = (caps, {k: self.value(k) for k in caps})
        self._scopes.append(entry)
        try:
            yield self
        finally:
            self._scopes.pop()

    @contextmanager
    def measure(self, name):
        begin = monotonic()
        try:
            yield
        finally:
            self.timings[name] = self.timings.get(name, 0.0) + monotonic() - begin

    def report(self):
        return dict(
            counts=dict(sorted(self.counts.items())),
            checks=self.checks,
            reservations=self.reservations,
            live_labels=self.live,
            peak_live_labels=self.peak_live,
            interruptions=list(self.interruptions),
            elapsed_seconds=monotonic() - self._started,
            timings=dict(self.timings),
        )


@dataclass(frozen=True, slots=True)
class DecoderLimits:
    labels: int = 50_000
    checks: int = 5_000_000
    alternatives: int = 500_000
    timing_labels: int = 20_000
    timing_alternatives: int = 200_000
    validator_checks: int = 1_000_000

    def __post_init__(self):
        for name in self.__dataclass_fields__:
            if type(getattr(self, name)) is not int or getattr(self, name) < 0:
                raise ModelError(f"Invalid decoder limit {name}")


def decoder_limits_from_args(args):
    """Optional per-decode caps; all defaults remain exactly v0.6.1 values.

    The local checks cap is *not* the global SearchBudget checks cap.
    Both remain enforced, and a raised local limit cannot create credits.
    """
    names = {
        "decoder_checks": "checks",
        "decoder_labels": "labels",
        "decoder_alternatives": "alternatives",
        "decoder_timing_labels": "timing_labels",
        "decoder_timing_alternatives": "timing_alternatives",
        "decoder_validator_checks": "validator_checks",
    }
    original = DecoderLimits()
    updates = {}
    for arg, key in names.items():
        value = getattr(args, arg, None)
        if value is not None:
            if type(value) is not int or value < 1:
                raise ModelError(f"{arg} must be a positive integer")
            updates[key] = value
    from dataclasses import replace
    return replace(original, **updates)

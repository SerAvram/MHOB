"""Exact decimal input and integer ticks. No binary float in time conversion."""

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from mhbo_warehouse.errors import ModelError


def decimal(value: str | int | Decimal) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ModelError("Use a decimal string, Decimal or integer, not float")
    try:
        result = Decimal(value)
    except Exception as exc:
        raise ModelError(f"Invalid decimal: {value!r}") from exc
    if not result.is_finite():
        raise ModelError("Non-finite decimal")
    return result


def integer(value: int, name: str = "tick") -> int:
    if type(value) is not int:
        raise ModelError(f"{name} must be an integer (bool and float forbidden)")
    return value


def ceil_fraction(value: Fraction) -> int:
    return -(-value.numerator // value.denominator)


@dataclass(frozen=True, slots=True)
class TimeBase:
    quantum_s: Decimal

    def __post_init__(self):
        object.__setattr__(self, "quantum_s", decimal(self.quantum_s))
        if self.quantum_s <= 0:
            raise ModelError("quantum_s must be positive")

    def duration_ticks(self, seconds: str | int | Decimal) -> int:
        seconds = decimal(seconds)
        if seconds < 0:
            raise ModelError("Negative duration")
        return ceil_fraction(Fraction(seconds) / Fraction(self.quantum_s))

    def exact_tick(self, seconds: str | int | Decimal) -> int:
        value = Fraction(decimal(seconds)) / Fraction(self.quantum_s)
        if value.denominator != 1:
            raise ModelError("Timestamp does not lie on the time grid")
        return value.numerator

    def seconds(self, ticks: int) -> Decimal:
        return self.quantum_s * integer(ticks)

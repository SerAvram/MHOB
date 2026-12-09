"""Symmetric stop–turn–go profiles and time stretching after quantization."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from math import isqrt
from .timebase import TimeBase, decimal, ceil_fraction
from mhbo_warehouse.errors import ModelError

PI = Decimal("3.1415926535897932384626433832795028841971693993751")
ANGLE_TOLERANCE = Decimal(
    "1e-9"
)  # orientation comparisons only, never interval boundaries


def angle_delta(source: Decimal, target: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 50
        d = (decimal(target) - decimal(source)) % (2 * PI)
        if d > PI:
            d -= 2 * PI
        if d < -PI:
            d += 2 * PI
        return abs(d)


@dataclass(frozen=True, slots=True)
class MotionProfile:
    distance: Decimal
    acceleration: Decimal
    peak_speed: Decimal
    acceleration_time: Decimal
    cruise_time: Decimal
    nominal_seconds: Decimal
    ticks: int
    quantized_seconds: Decimal
    kind: str

    @property
    def stretch(self) -> Decimal:
        return (
            self.quantized_seconds / self.nominal_seconds
            if self.nominal_seconds
            else Decimal(1)
        )

    def sample(self, elapsed_seconds: Decimal) -> tuple[Decimal, Decimal, Decimal]:
        """Displacement, speed, acceleration of the stretched continuous profile."""
        elapsed = decimal(elapsed_seconds)
        if elapsed < 0 or elapsed > self.quantized_seconds:
            raise ModelError("Profile sample outside operation")
        if not self.nominal_seconds:
            return Decimal(0), Decimal(0), Decimal(0)
        if elapsed == self.quantized_seconds:
            return self.distance, Decimal(0), Decimal(0)
        with localcontext() as ctx:
            ctx.prec = 50
            scale = self.stretch
            t = elapsed / scale
            a, ta, tc, v = (
                self.acceleration,
                self.acceleration_time,
                self.cruise_time,
                self.peak_speed,
            )
            if t < ta:
                return a * t * t / 2, a * t / scale, a / (scale * scale)
            if t < ta + tc:
                return a * ta * ta / 2 + v * (t - ta), v / scale, Decimal(0)
            remaining = self.nominal_seconds - t
            return (
                self.distance - a * remaining * remaining / 2,
                a * remaining / scale,
                -a / (scale * scale),
            )


def profile(
    distance: Decimal,
    speed: Decimal,
    acceleration: Decimal,
    timebase: TimeBase,
    *,
    allow_zero: bool = False,
) -> MotionProfile:
    """Equations 2.8–2.10. Exact rational comparisons determine tick count."""
    d, v, a = map(decimal, (distance, speed, acceleration))
    if d < 0 or (d == 0 and not allow_zero) or v <= 0 or a <= 0:
        raise ModelError("Invalid motion parameters")
    with localcontext() as ctx:
        ctx.prec = 50
        if d == 0:
            return MotionProfile(
                d,
                a,
                Decimal(0),
                Decimal(0),
                Decimal(0),
                Decimal(0),
                0,
                Decimal(0),
                "zero",
            )
        triangle = Fraction(d) * Fraction(a) <= Fraction(v) ** 2
        if triangle:
            ta = (d / a).sqrt()
            nominal = 2 * ta
            peak, cruise = a * ta, Decimal(0)
            # Minimum integer k such that (k Δt)^2 >= 4d/a: no sqrt rounding at a grid boundary.
            squared = (
                4 * Fraction(d) / Fraction(a) / (Fraction(timebase.quantum_s) ** 2)
            )
            k = isqrt(squared.numerator // squared.denominator)
            if k * k * squared.denominator < squared.numerator:
                k += 1
        else:
            exact = Fraction(d) / Fraction(v) + Fraction(v) / Fraction(a)
            nominal = Decimal(exact.numerator) / Decimal(exact.denominator)
            ta, peak = v / a, v
            cruise = nominal - 2 * ta
            k = ceil_fraction(exact / Fraction(timebase.quantum_s))
        return MotionProfile(
            d,
            a,
            peak,
            ta,
            cruise,
            nominal,
            k,
            timebase.seconds(k),
            "triangular" if triangle else "trapezoidal",
        )


def travel_profile(
    length: Decimal,
    robot_speed: Decimal,
    edge_speed: Decimal,
    acceleration: Decimal,
    braking_limit: Decimal,
    timebase: TimeBase,
) -> MotionProfile:
    # The thesis uses a normative *symmetric* a, not unequal acceleration branches.
    if decimal(acceleration) > decimal(braking_limit):
        raise ModelError("Normative acceleration exceeds available symmetric braking")
    return profile(
        length, min(decimal(robot_speed), decimal(edge_speed)), acceleration, timebase
    )


def turn_profile(
    angle: Decimal,
    angular_speed: Decimal,
    angular_acceleration: Decimal,
    timebase: TimeBase,
) -> MotionProfile:
    angle = decimal(angle)
    if angle < 0 or angle > PI:
        raise ModelError("Turn angle must lie in [0,pi]")
    return profile(
        angle, angular_speed, angular_acceleration, timebase, allow_zero=True
    )

from decimal import Decimal as D
import pytest
from mhbo_warehouse.errors import ModelError
from mhbo_warehouse.motion.timebase import TimeBase
from mhbo_warehouse.motion.kinematics import (
    profile,
    travel_profile,
    turn_profile,
    PI,
    angle_delta,
)


@pytest.mark.parametrize(
    "length,seconds,kind",
    [
        ("4", "5", "trapezoidal"),
        ("2", "3", "trapezoidal"),
        ("1", "2", "triangular"),
        (".25", "1", "triangular"),
    ],
)
def test_motion_reference_cases(length, seconds, kind):
    p = travel_profile(D(length), D(1), D(1), D(1), D(1), TimeBase(D(".1")))
    assert p.quantized_seconds == D(seconds)
    assert p.kind == kind
    assert p.sample(p.quantized_seconds) == (D(length), D(0), D(0))


def test_edge_speed_limit():
    p = travel_profile(D(4), D(2), D(1), D(1), D(1), TimeBase(D(".1")))
    assert p.ticks == 50


@pytest.mark.parametrize("angle,ticks", [(D(0), 0), (PI / 2, 20), (PI, 30)])
def test_turn(angle, ticks):
    p = turn_profile(angle, PI / 2, PI / 2, TimeBase(D(".1")))
    assert p.ticks == ticks


def test_triangle_rounding_and_stretch():
    p = profile(D(".3"), D(1), D(1), TimeBase(D(".1")))
    assert p.ticks == 11
    assert p.stretch > 1
    distance, speed, acceleration = p.sample(p.quantized_seconds / 4)
    assert 0 < distance < D(".3")
    assert speed <= p.peak_speed
    assert acceleration <= D(1)
    assert p.sample(p.quantized_seconds) == (D(".3"), D(0), D(0))


def test_profile_continuity_and_distance():
    p = profile(D(4), D(1), D(1), TimeBase(D(".3")))
    assert p.ticks == 17
    at_accel = p.acceleration_time * p.stretch
    at_brake = (p.acceleration_time + p.cruise_time) * p.stretch
    assert abs(p.sample(at_accel)[0] - D(".5")) < D("1e-25")
    assert abs(p.sample(at_brake)[0] - D("3.5")) < D("1e-25")
    values = [p.sample(p.quantized_seconds * D(i) / 100)[0] for i in range(101)]
    assert values == sorted(values)


def test_exact_quantization_near_boundary():
    tb = TimeBase(D(".1"))
    assert tb.duration_ticks("0.3") == 3
    assert tb.duration_ticks("0.3000000000000000000000000001") == 4
    assert tb.exact_tick("-0.2") == -2
    with pytest.raises(ModelError):
        tb.exact_tick(".15")
    with pytest.raises(ModelError):
        tb.duration_ticks(0.3)


@pytest.mark.parametrize("quantum", ["0", "-1", "NaN", "Infinity"])
def test_bad_quantum(quantum):
    with pytest.raises(ModelError):
        TimeBase(D(quantum))


@pytest.mark.parametrize("args", [(0, 1, 1), (-1, 1, 1), (1, 0, 1), (1, 1, 0)])
def test_invalid_profile(args):
    with pytest.raises(ModelError):
        profile(*(D(x) for x in args), TimeBase(D(".1")))


def test_braking_constraint():
    with pytest.raises(ModelError):
        travel_profile(D(4), D(1), D(1), D(2), D(1), TimeBase(D(".1")))


def test_turn_shortest_wrap():
    assert abs(angle_delta(PI - D(".1"), -PI + D(".1")) - D(".2")) < D("1e-25")
    with pytest.raises(ModelError):
        turn_profile(PI + 1, D(1), D(1), TimeBase(D(".1")))

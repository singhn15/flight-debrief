"""Distance and bearing, checked against known reference values."""
from __future__ import annotations

import numpy as np
import pytest

from flightdebrief.geo import bearing, haversine, local_xy, signed_heading_delta


def test_haversine_zero_for_identical_points():
    assert haversine(28.26, 83.93, 28.26, 83.93) == pytest.approx(0.0)


def test_haversine_one_degree_of_latitude():
    """One degree of latitude is about 111.2 km anywhere on the globe."""
    assert haversine(28.0, 83.0, 29.0, 83.0) == pytest.approx(111195, rel=1e-3)


def test_haversine_one_degree_of_longitude_shrinks_with_latitude():
    at_equator = haversine(0.0, 83.0, 0.0, 84.0)
    at_28_north = haversine(28.0, 83.0, 28.0, 84.0)
    assert at_28_north == pytest.approx(at_equator * np.cos(np.radians(28)), rel=1e-3)


def test_haversine_is_symmetric():
    forward = haversine(28.26, 83.93, 28.23, 83.95)
    backward = haversine(28.23, 83.95, 28.26, 83.93)
    assert forward == pytest.approx(backward)


def test_haversine_vectorizes():
    lats = np.array([28.0, 28.1, 28.2])
    lons = np.array([83.0, 83.0, 83.0])
    result = haversine(lats[:-1], lons[:-1], lats[1:], lons[1:])
    assert result.shape == (2,)
    assert np.all(result > 0)


@pytest.mark.parametrize(
    "dlat,dlon,expected",
    [
        (1.0, 0.0, 0.0),  # due north
        (0.0, 1.0, 90.0),  # due east
        (-1.0, 0.0, 180.0),  # due south
        (0.0, -1.0, 270.0),  # due west
    ],
)
def test_bearing_cardinal_directions(dlat, dlon, expected):
    assert bearing(28.0, 83.0, 28.0 + dlat, 83.0 + dlon) == pytest.approx(
        expected, abs=0.5
    )


def test_bearing_is_always_in_range():
    rng = np.random.default_rng(0)
    lat1, lon1 = 28.0, 83.0
    lat2 = lat1 + rng.normal(0, 0.1, 200)
    lon2 = lon1 + rng.normal(0, 0.1, 200)
    result = bearing(lat1, lon1, lat2, lon2)
    assert np.all(result >= 0) and np.all(result < 360)


@pytest.mark.parametrize(
    "a,b,expected",
    [
        (10, 20, 10),
        (20, 10, -10),
        (350, 10, 20),  # wraps forward through north
        (10, 350, -20),  # wraps backward through north
        (0, 0, 0),
    ],
)
def test_signed_heading_delta_wraps_the_short_way(a, b, expected):
    assert signed_heading_delta(a, b) == pytest.approx(expected)


def test_signed_heading_delta_resolves_an_exact_reversal_to_minus_180():
    """A 180 degree reversal is equally a left or a right turn. The formula
    picks -180; pinned here so the ambiguity is a documented choice rather
    than a surprise."""
    assert signed_heading_delta(0, 180) == pytest.approx(-180)
    assert signed_heading_delta(90, 270) == pytest.approx(-180)


def test_local_xy_is_centered_on_the_reference_point():
    x, y = local_xy(28.0, 83.0, 28.0, 83.0)
    assert x == pytest.approx(0.0)
    assert y == pytest.approx(0.0)


def test_local_xy_matches_haversine_over_short_distances():
    """The flat projection is only used for circle geometry, but it should
    still agree with the real distance over the scale of a thermal."""
    lat0, lon0 = 28.26, 83.93
    lat1, lon1 = 28.265, 83.935
    x, y = local_xy(lat1, lon1, lat0, lon0)
    flat = float(np.hypot(x, y))
    true = float(haversine(lat0, lon0, lat1, lon1))
    assert flat == pytest.approx(true, rel=0.01)

"""Wind estimation.

The grid search is checked against a synthetic flight with a known wind
injected, which is the only way to know whether the fit is right -- on real
flights there is nothing to compare it against, which is exactly why the
module reports its confidence.
"""
from __future__ import annotations

import numpy as np
import pytest

from flightdebrief.config import Config
from flightdebrief.parser import Fix, FixSeries
from flightdebrief.segments import find_turns
from flightdebrief.series import compute_series
from flightdebrief.wind import _circular_mean, estimate_wind

M_PER_DEG_LAT = 110574.0


def flight_in_wind(
    wind_from_deg: float,
    wind_ms: float,
    airspeed_ms: float = 9.5,
    n_circles: int = 6,
    period_s: int = 24,
) -> FixSeries:
    """A pilot circling at constant airspeed while the air moves.

    Ground track = airspeed circle + wind drift, which is what the grid
    search has to undo.
    """
    lat0, lon0 = 28.0, 83.0
    m_per_deg_lon = 111320.0 * np.cos(np.radians(lat0))

    # Wind vector points downwind (where the air is going).
    toward = np.radians((wind_from_deg + 180) % 360)
    wind_x = wind_ms * np.sin(toward)  # east
    wind_y = wind_ms * np.cos(toward)  # north

    x = y = 0.0
    fixes = []
    for t in range(n_circles * period_s):
        heading = 2 * np.pi * t / period_s
        x += (airspeed_ms * np.sin(heading) + wind_x)
        y += (airspeed_ms * np.cos(heading) + wind_y)
        fixes.append(
            Fix(
                t_s=t,
                lat=lat0 + y / M_PER_DEG_LAT,
                lon=lon0 + x / m_per_deg_lon,
                pressure_alt_m=1500.0 + t * 0.5,
                gnss_alt_m=1500.0 + t * 0.5,
                valid="A",
            )
        )
    return FixSeries.from_fixes(fixes)


@pytest.mark.parametrize(
    "from_deg,speed_ms",
    [(0.0, 4.0), (90.0, 3.0), (180.0, 5.0), (270.0, 3.5)],
)
def test_recovers_an_injected_wind(from_deg, speed_ms):
    """The only way to know whether the estimate is right: inject a known
    wind and see if it comes back."""
    config = Config()
    fixes = flight_in_wind(from_deg, speed_ms)
    series = compute_series(fixes, config)
    turns = find_turns(fixes, series, config)
    wind = estimate_wind(fixes, series, turns, config)

    assert wind.source == "circle-drift"
    # Measuring drift over whole circles makes this near-exact, not
    # approximate: the circle's own geometry cancels over 360 degrees.
    assert wind.speed_kmh == pytest.approx(speed_ms * 3.6, abs=0.5)
    # Compare bearings modulo 360 so 359 vs 1 isn't a 358-degree error.
    error = abs((wind.from_deg - from_deg + 180) % 360 - 180)
    assert error < 5, f"wind direction off by {error:.0f} deg"


def test_circle_drift_is_preferred_over_the_whole_flight_fit():
    """Circle drift measures the wind directly; the fit infers it from an
    assumption (constant airspeed) that pilots violate."""
    config = Config()
    fixes = flight_in_wind(90.0, 4.0, n_circles=8)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)

    assert wind.source == "circle-drift"
    assert wind.n_circles > 0
    # The fit is still reported, for comparison only.
    assert wind.fit_speed_kmh is not None
    assert wind.fit_from_deg is not None


def test_both_methods_agree_on_direction_in_clean_conditions():
    config = Config()
    fixes = flight_in_wind(135.0, 4.0, n_circles=8)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
    assert wind.direction_agreement_deg is not None
    assert wind.direction_agreement_deg < 25


def test_a_single_circle_is_not_enough_to_measure_drift():
    """One circle gives a centre but nothing to compare it against, and
    comparing halves of it would measure geometry rather than wind."""
    config = Config()
    fixes = flight_in_wind(90.0, 4.0, n_circles=1)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
    assert wind.n_circles == 0
    assert wind.source == "whole-flight fit"


def test_circles_are_split_by_heading_not_by_time():
    """A run of N full circles yields N-1 drift estimates, however the bank
    angle varied through it."""
    from flightdebrief.wind import _split_into_circles

    config = Config()
    fixes = flight_in_wind(90.0, 4.0, n_circles=8)
    series = compute_series(fixes, config)
    turns = find_turns(fixes, series, config)
    spans = _split_into_circles(
        series.heading_deg, turns[0].start_idx, turns[0].end_idx
    )
    assert len(spans) >= 6, f"expected ~8 circles, split into {len(spans)}"
    # Spans are consecutive and non-overlapping, so no sample is counted
    # into two circles.
    for (_, end), (start, _) in zip(spans, spans[1:]):
        assert start >= end


def test_speed_uncertainty_is_the_interquartile_range():
    """The full min-max across circles is dominated by the noisiest single
    half-circle; the middle half is the honest bound."""
    config = Config()
    fixes = flight_in_wind(90.0, 4.0, n_circles=8)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)

    assert wind.speed_p25_kmh is not None and wind.speed_p75_kmh is not None
    assert wind.speed_p25_kmh <= wind.speed_kmh <= wind.speed_p75_kmh
    speeds = [d.drift_kmh for d in wind.circle_drifts]
    assert wind.speed_p25_kmh >= min(speeds)
    assert wind.speed_p75_kmh <= max(speeds)


def test_direction_consistency_is_high_in_a_steady_wind():
    config = Config()
    fixes = flight_in_wind(45.0, 4.0, n_circles=8)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
    assert wind.direction_consistency is not None
    assert wind.direction_consistency > 0.8
    assert wind.confidence == "good"


def test_bearings_are_averaged_as_vectors_not_numbers():
    """Two circles drifting toward 350 and 10 degrees average to north, not
    to south. Averaging bearings arithmetically is the classic bug here."""
    mean, consistency = _circular_mean(
        np.array([350.0, 10.0]), np.array([1.0, 1.0])
    )
    assert mean == pytest.approx(0.0, abs=0.5) or mean == pytest.approx(
        360.0, abs=0.5
    )
    assert consistency > 0.98


def test_scattered_bearings_report_low_consistency():
    mean, consistency = _circular_mean(
        np.array([0.0, 90.0, 180.0, 270.0]), np.ones(4)
    )
    assert consistency < 0.1, "opposing directions should cancel out"


def test_faster_circles_carry_more_weight():
    """A circle that barely drifted has a near-arbitrary bearing, so it
    should not pull the mean around as much as a fast one."""
    fast_east, _ = _circular_mean(
        np.array([90.0, 270.0]), np.array([20.0, 1.0])
    )
    assert fast_east == pytest.approx(90.0, abs=5)


def test_still_air_reports_no_wind():
    """The test that caught the real bug. Comparing two halves of a single
    circle measures the circle's geometry, not drift, and reported about
    17 km/h of wind in dead calm air. Measuring over whole circles gives
    zero, as it must."""
    config = Config()
    fixes = flight_in_wind(0.0, 0.0, n_circles=8)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
    assert wind.speed_kmh == pytest.approx(0.0, abs=0.5)
    # With no wind there is no direction either, and the scattered
    # per-circle bearings should say so rather than inventing one.
    assert wind.direction_consistency < 0.5
    assert wind.confidence == "low"


def test_a_straight_flight_falls_back_to_the_fit_and_says_so():
    """No circles means no direct measurement. Reporting the source is the
    point: a straight flight cannot pin down wind, and the figure shown
    should carry that caveat."""
    config = Config()
    lat, alt = 28.0, 1500.0
    fixes = []
    for i in range(200):
        lat += 10.0 / M_PER_DEG_LAT
        alt -= 1.0
        fixes.append(
            Fix(t_s=i, lat=lat, lon=83.0, pressure_alt_m=alt, gnss_alt_m=alt, valid="A")
        )
    series_fixes = FixSeries.from_fixes(fixes)
    series = compute_series(series_fixes, config)
    turns = find_turns(series_fixes, series, config)
    wind = estimate_wind(series_fixes, series, turns, config)

    assert wind.n_circles == 0
    assert wind.source == "whole-flight fit"
    assert wind.confidence == "low"
    assert wind.speed_p25_kmh is None
    assert wind.direction_consistency is None


def test_confidence_needs_several_agreeing_circles():
    config = Config()
    many = flight_in_wind(90.0, 4.0, n_circles=8)
    few = flight_in_wind(90.0, 4.0, n_circles=2)
    for fixes, expected in ((many, "good"), (few, ("moderate", "low"))):  # noqa: E501
        series = compute_series(fixes, config)
        wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
        if isinstance(expected, tuple):
            assert wind.confidence in expected
        else:
            assert wind.confidence == expected


def test_too_few_fixes_does_not_crash():
    config = Config()
    fixes = FixSeries.from_fixes(
        [
            Fix(t_s=i, lat=28.0, lon=83.0, pressure_alt_m=1500.0,
                gnss_alt_m=1500.0, valid="A")
            for i in range(5)
        ]
    )
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, [], config)
    assert wind.speed_kmh is None
    assert wind.source == "none"
    assert wind.confidence == "low"

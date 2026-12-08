"""Derived series, checked against hand-computed values on synthetic data.

These are the signals every metric downstream is built on, so the tests use
constructed series with known answers rather than real flights.
"""
from __future__ import annotations

import numpy as np
import pytest

from flightdebrief.config import Config
from flightdebrief.parser import Fix, FixSeries
from flightdebrief.series import compute_series, smooth, total_degrees_turned


def make_series(
    *,
    n: int = 60,
    dt: int = 1,
    climb_ms: float = 0.0,
    start_alt: float = 1000.0,
    lat: float = 28.0,
    lon: float = 83.0,
    lat_step: float = 0.0,
    lon_step: float = 0.0,
) -> FixSeries:
    """A straight-line flight with a constant climb rate."""
    fixes = [
        Fix(
            t_s=i * dt,
            lat=lat + i * lat_step,
            lon=lon + i * lon_step,
            pressure_alt_m=start_alt + climb_ms * i * dt,
            gnss_alt_m=start_alt + climb_ms * i * dt,
            valid="A",
        )
        for i in range(n)
    ]
    return FixSeries.from_fixes(fixes)


# --- smoothing ----------------------------------------------------------


def test_smooth_preserves_a_constant():
    values = np.full(20, 5.0)
    assert smooth(values, 3) == pytest.approx(values)


def test_smooth_averages_its_window():
    values = np.array([0.0, 0.0, 9.0, 0.0, 0.0])
    # window=1 averages each point with its immediate neighbours
    result = smooth(values, 1)
    assert result[2] == pytest.approx(3.0)
    assert result[1] == pytest.approx(3.0)


def test_smooth_shrinks_the_window_at_the_edges():
    """Edge entries average fewer samples rather than being padded or
    dropped -- matching the prototype behaviour the goldens were built on."""
    values = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    result = smooth(values, 1)
    assert result[0] == pytest.approx(1.5)  # mean of [1, 2]
    assert result[-1] == pytest.approx(4.5)  # mean of [4, 5]


def test_smooth_window_zero_is_a_passthrough():
    values = np.array([1.0, 7.0, 2.0])
    assert smooth(values, 0) == pytest.approx(values)


def test_smooth_handles_an_empty_array():
    assert len(smooth(np.array([]), 3)) == 0


# --- vario --------------------------------------------------------------


def test_vario_recovers_a_constant_climb_rate():
    fixes = make_series(n=120, climb_ms=1.5)
    series = compute_series(fixes, Config())
    # Ignore the smoothing ramp-up at both ends.
    assert series.vario_ms[20:-20] == pytest.approx(1.5, abs=0.01)


def test_vario_recovers_a_constant_sink_rate():
    fixes = make_series(n=120, climb_ms=-1.1)
    series = compute_series(fixes, Config())
    assert series.vario_ms[20:-20] == pytest.approx(-1.1, abs=0.01)


def test_vario_is_zero_in_level_flight():
    fixes = make_series(n=60, climb_ms=0.0)
    series = compute_series(fixes, Config())
    assert series.vario_ms == pytest.approx(0.0, abs=1e-9)


def test_vario_uses_actual_dt_not_an_assumed_cadence():
    """The same climb rate sampled every 3 s must read the same as every
    1 s. These logs really do have 2-3 s gaps, so this is the bug that
    would silently scale every vertical number."""
    fast = compute_series(make_series(n=120, dt=1, climb_ms=1.0), Config())
    slow = compute_series(make_series(n=120, dt=3, climb_ms=1.0), Config())
    assert fast.vario_ms[20:-20] == pytest.approx(1.0, abs=0.01)
    assert slow.vario_ms[20:-20] == pytest.approx(1.0, abs=0.01)


# --- speed --------------------------------------------------------------


def test_speed_matches_the_distance_covered():
    # ~0.0001 deg of latitude per second is about 11.1 m/s
    fixes = make_series(n=60, lat_step=0.0001)
    series = compute_series(fixes, Config())
    assert series.speed_ms[1:] == pytest.approx(11.12, abs=0.05)


def test_speed_is_zero_when_stationary():
    series = compute_series(make_series(n=30), Config())
    assert series.speed_ms == pytest.approx(0.0)


# --- heading and turn rate ----------------------------------------------


def test_heading_of_a_northbound_track():
    series = compute_series(make_series(n=30, lat_step=0.0001), Config())
    assert series.heading_deg[1:] == pytest.approx(0.0, abs=0.5)


def test_heading_of_an_eastbound_track():
    series = compute_series(make_series(n=30, lon_step=0.0001), Config())
    assert series.heading_deg[1:] == pytest.approx(90.0, abs=0.5)


def test_turn_rate_is_zero_in_straight_flight():
    series = compute_series(make_series(n=60, lat_step=0.0001), Config())
    assert series.turn_rate_deg_s[5:-5] == pytest.approx(0.0, abs=0.5)


def _circling_fixes(period_s: int = 24, n: int = 120, clockwise: bool = True) -> FixSeries:
    """A pilot flying circles of a known period, so the expected turn rate
    is exactly 360/period degrees per second."""
    radius_deg = 0.0005
    sign = 1 if clockwise else -1
    fixes = []
    for i in range(n):
        angle = sign * 2 * np.pi * i / period_s
        fixes.append(
            Fix(
                t_s=i,
                lat=28.0 + radius_deg * np.cos(angle),
                lon=83.0 + radius_deg * np.sin(angle),
                pressure_alt_m=1000.0,
                gnss_alt_m=1000.0,
                valid="A",
            )
        )
    return FixSeries.from_fixes(fixes)


def test_turn_rate_recovers_a_known_circling_rate():
    """Averaged over whole circles the rate is exact. The instantaneous
    value oscillates by about +/-1.2 deg/s because the finite turn-rate
    window lands on a varying number of discrete chord bearings -- bounded
    here so a real regression in the window math would still show up."""
    series = compute_series(_circling_fixes(period_s=24), Config())
    expected = 360 / 24  # 15 deg/s
    steady = series.turn_rate_deg_s[20:-20]
    assert float(np.mean(steady)) == pytest.approx(expected, abs=0.2)
    assert float(np.max(np.abs(steady - expected))) < 1.5


def test_turn_rate_sign_distinguishes_left_from_right():
    right = compute_series(_circling_fixes(clockwise=True), Config())
    left = compute_series(_circling_fixes(clockwise=False), Config())
    assert np.mean(right.turn_rate_deg_s[20:-20]) > 5
    assert np.mean(left.turn_rate_deg_s[20:-20]) < -5


def test_total_degrees_turned_counts_full_circles():
    fixes = _circling_fixes(period_s=24, n=100)
    series = compute_series(fixes, Config())
    # Two full circles over 48 samples at 1 Hz.
    total = total_degrees_turned(series.heading_deg, 10, 58)
    assert abs(total) == pytest.approx(720, abs=30)


def test_total_degrees_turned_is_zero_on_a_straight_line():
    series = compute_series(make_series(n=60, lat_step=0.0001), Config())
    assert total_degrees_turned(series.heading_deg, 5, 50) == pytest.approx(0, abs=5)


def test_total_degrees_turned_degenerate_window():
    series = compute_series(make_series(n=30, lat_step=0.0001), Config())
    assert total_degrees_turned(series.heading_deg, 10, 10) == 0.0


def test_heading_holds_through_a_stationary_patch():
    """A pair of identical fixes yields an arbitrary bearing; carrying the
    previous heading forward stops that from looking like a violent turn."""
    fixes_list = [
        Fix(t_s=i, lat=28.0 + i * 0.0001, lon=83.0, pressure_alt_m=1000.0,
            gnss_alt_m=1000.0, valid="A")
        for i in range(10)
    ]
    # Five seconds parked on exactly the same spot.
    for i in range(10, 15):
        fixes_list.append(
            Fix(t_s=i, lat=fixes_list[9].lat, lon=83.0, pressure_alt_m=1000.0,
                gnss_alt_m=1000.0, valid="A")
        )
    series = compute_series(FixSeries.from_fixes(fixes_list), Config())
    assert series.heading_deg[10:15] == pytest.approx(series.heading_deg[9], abs=0.1)


def test_smoothing_windows_are_configurable():
    fixes = make_series(n=120, climb_ms=1.0)
    sharp = compute_series(fixes, Config(vario_smoothing_window_1=0, vario_smoothing_window_2=0))
    smoothed = compute_series(fixes, Config(vario_smoothing_window_1=10, vario_smoothing_window_2=10))
    # Both recover the true rate in steady state, but the heavier window
    # ramps up over more samples at the start.
    assert sharp.vario_ms[5] == pytest.approx(1.0, abs=0.01)
    assert smoothed.vario_ms[5] != pytest.approx(1.0, abs=0.01)

"""Event detection: lift segments, turns, thermals and glide ratio.

Built on synthetic flights with known structure -- a single climb, a known
number of circles -- so a detector that double-counts or merges events is
caught by an exact number rather than by eyeballing a real flight.
"""
from __future__ import annotations

import numpy as np
import pytest

from flightdebrief.config import Config
from flightdebrief.parser import Fix, FixSeries
from flightdebrief.segments import (
    compute_segments,
    find_lift_segments,
    find_turns,
    summarize_turns,
)
from flightdebrief.series import compute_series


def straight_flight(climb_profile: list[float]) -> FixSeries:
    """Fly due north at ~10 m/s with a per-second climb rate profile."""
    lat, lon, alt = 28.0, 83.0, 1000.0
    fixes = []
    for i, climb in enumerate(climb_profile):
        lat += 10.0 / 111195.0
        alt += climb
        fixes.append(
            Fix(t_s=i, lat=lat, lon=lon, pressure_alt_m=alt, gnss_alt_m=alt, valid="A")
        )
    return FixSeries.from_fixes(fixes)


def circling_flight(
    n_circles: float, period_s: int = 24, climb_ms: float = 0.0, lead_in: int = 30
) -> FixSeries:
    """Straight flight, then a known number of circles, then straight.

    The lead-in and run-out join the circle along its tangent at the entry
    and exit points. Matching position alone is not enough -- a heading kink
    at the join registers as turning and inflates the measured degrees.
    """
    lat0, lon0, radius = 28.0, 83.0, 0.0005
    step = 0.0001  # ~11 m per second
    alt = 1000.0
    fixes: list[Fix] = []
    t = 0

    # The circle starts at angle 0 (due north of centre), where clockwise
    # motion runs due east. So approach that point from the west, heading
    # east, arriving exactly on it.
    entry_lat = lat0 + radius
    for i in range(lead_in, 0, -1):
        fixes.append(
            Fix(t_s=t, lat=entry_lat, lon=lon0 - step * i,
                pressure_alt_m=alt, gnss_alt_m=alt, valid="A")
        )
        t += 1

    n_samples = int(n_circles * period_s)
    for i in range(n_samples):
        angle = 2 * np.pi * i / period_s
        alt += climb_ms
        fixes.append(
            Fix(
                t_s=t,
                lat=lat0 + radius * np.cos(angle),
                lon=lon0 + radius * np.sin(angle),
                pressure_alt_m=alt,
                gnss_alt_m=alt,
                valid="A",
            )
        )
        t += 1

    # Leave from wherever the circle ended, continuing on its tangent.
    exit_angle = 2 * np.pi * n_samples / period_s
    exit_lat = lat0 + radius * np.cos(exit_angle)
    exit_lon = lon0 + radius * np.sin(exit_angle)
    tangent_lat = -np.sin(exit_angle)
    tangent_lon = np.cos(exit_angle)
    for i in range(1, 31):
        fixes.append(
            Fix(
                t_s=t,
                lat=exit_lat + step * tangent_lat * i,
                lon=exit_lon + step * tangent_lon * i,
                pressure_alt_m=alt,
                gnss_alt_m=alt,
                valid="A",
            )
        )
        t += 1
    return FixSeries.from_fixes(fixes)


# --- lift segments ------------------------------------------------------


def test_finds_a_single_sustained_lift_segment():
    # 40 s of sink, 30 s of 1 m/s lift, 40 s of sink
    profile = [-1.0] * 40 + [1.0] * 30 + [-1.0] * 40
    fixes = straight_flight(profile)
    config = Config()
    segments = find_lift_segments(fixes, compute_series(fixes, config), config)
    assert len(segments) == 1
    assert segments[0].gain_m == pytest.approx(30, abs=6)
    assert segments[0].peak_vario_ms == pytest.approx(1.0, abs=0.1)


def test_ignores_lift_shorter_than_the_minimum_duration():
    # A 4 s blip, below the 8 s gate.
    profile = [-1.0] * 40 + [1.5] * 4 + [-1.0] * 40
    fixes = straight_flight(profile)
    config = Config()
    segments = find_lift_segments(fixes, compute_series(fixes, config), config)
    assert segments == []


def test_ignores_lift_weaker_than_the_threshold():
    # Sustained but only +0.1 m/s, below the 0.3 m/s gate.
    profile = [-1.0] * 40 + [0.1] * 40 + [-1.0] * 40
    fixes = straight_flight(profile)
    config = Config()
    segments = find_lift_segments(fixes, compute_series(fixes, config), config)
    assert segments == []


def test_lift_flown_straight_through_shows_a_small_heading_change():
    """The whole point of the heading-change column: distinguishing lift
    that was cored from lift that was flown through."""
    profile = [-1.0] * 30 + [1.5] * 30 + [-1.0] * 30
    fixes = straight_flight(profile)
    config = Config()
    segments = find_lift_segments(fixes, compute_series(fixes, config), config)
    assert len(segments) == 1
    assert abs(segments[0].net_heading_change_deg) < 20


def test_lift_that_was_cored_shows_a_large_heading_change():
    fixes = circling_flight(n_circles=3, climb_ms=1.0)
    config = Config()
    segments = find_lift_segments(fixes, compute_series(fixes, config), config)
    assert segments, "expected to find the climb"
    assert max(abs(seg.net_heading_change_deg) for seg in segments) > 300


# --- turns --------------------------------------------------------------


def test_counts_a_known_number_of_circles_as_one_continuous_turn():
    """Three continuous circles in the same direction is one turn run of
    about 1080 degrees -- not three separate turns."""
    fixes = circling_flight(n_circles=3)
    config = Config()
    turns = find_turns(fixes, compute_series(fixes, config), config)
    assert len(turns) == 1
    assert abs(turns[0].degrees_turned) == pytest.approx(1080, abs=90)
    assert turns[0].direction == "right"


def test_ignores_a_turn_below_the_total_degrees_gate():
    """A quarter circle (90 deg) is under the 150 deg gate."""
    fixes = circling_flight(n_circles=0.25)
    config = Config()
    turns = find_turns(fixes, compute_series(fixes, config), config)
    assert turns == []


def test_detects_turn_direction():
    config = Config()
    lat0, lon0, radius = 28.0, 83.0, 0.0005
    fixes = []
    for i in range(96):
        angle = -2 * np.pi * i / 24  # anticlockwise
        fixes.append(
            Fix(t_s=i, lat=lat0 + radius * np.cos(angle), lon=lon0 + radius * np.sin(angle),
                pressure_alt_m=1000.0, gnss_alt_m=1000.0, valid="A")
        )
    series_fixes = FixSeries.from_fixes(fixes)
    turns = find_turns(series_fixes, compute_series(series_fixes, config), config)
    assert turns
    assert turns[0].direction == "left"
    assert turns[0].degrees_turned < 0


def test_turn_summary_splits_gained_from_lost():
    turns_gained = circling_flight(n_circles=3, climb_ms=1.0)
    turns_lost = circling_flight(n_circles=3, climb_ms=-1.0)
    config = Config()

    gained = find_turns(turns_gained, compute_series(turns_gained, config), config)
    lost = find_turns(turns_lost, compute_series(turns_lost, config), config)
    summary = summarize_turns(gained + lost, config)

    assert summary.n_gained == 1
    assert summary.n_lost == 1
    assert summary.total_gain_m > 0
    assert summary.total_loss_m < 0
    assert summary.share_of_turns_gaining == pytest.approx(0.5)


def test_turn_summary_of_no_turns_is_not_a_crash():
    summary = summarize_turns([], Config())
    assert summary.n_turns == 0
    assert np.isnan(summary.share_of_turns_gaining)
    assert np.isnan(summary.mean_rate_gained_deg_s)


def test_big_circle_count_uses_its_own_threshold():
    fixes = circling_flight(n_circles=3)
    config = Config()
    turns = find_turns(fixes, compute_series(fixes, config), config)
    summary = summarize_turns(turns, config)
    assert summary.n_big_circles == 1  # 1080 deg clears the 300 deg gate


# --- thermals and glide ratio -------------------------------------------


def test_thermal_requires_both_gain_and_duration():
    config = Config()
    # 30 s at 1 m/s = 30 m gain: clears both gates.
    good = straight_flight([-1.0] * 30 + [1.0] * 30 + [-1.0] * 30)
    # 30 s at 0.3 m/s = 9 m gain: clears duration, fails the 15 m gain gate.
    weak = straight_flight([-1.0] * 30 + [0.3] * 30 + [-1.0] * 30)

    assert len(compute_segments(good, compute_series(good, config), config).thermals) == 1
    assert compute_segments(weak, compute_series(weak, config), config).thermals == []


def test_glide_ratio_of_a_known_glide():
    """10 m/s forward at 1 m/s down is a glide ratio of 10."""
    fixes = straight_flight([-1.0] * 120)
    config = Config()
    segments = compute_segments(fixes, compute_series(fixes, config), config)
    assert segments.glide.achieved_glide_ratio == pytest.approx(10.0, rel=0.1)


def test_glide_ratio_is_none_without_enough_descent():
    """Level flight has no glide to measure -- report nothing rather than
    dividing by a near-zero height loss."""
    fixes = straight_flight([0.0] * 120)
    config = Config()
    segments = compute_segments(fixes, compute_series(fixes, config), config)
    assert segments.glide.achieved_glide_ratio is None


def test_best_thermal_is_the_biggest_gain():
    profile = (
        [-1.0] * 20 + [1.0] * 30 + [-1.0] * 20 + [1.0] * 60 + [-1.0] * 20
    )
    fixes = straight_flight(profile)
    config = Config()
    segments = compute_segments(fixes, compute_series(fixes, config), config)
    assert len(segments.thermals) == 2
    assert segments.best_thermal is not None
    assert segments.best_thermal.gain_m == max(t.gain_m for t in segments.thermals)

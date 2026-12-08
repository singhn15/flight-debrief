"""Lift opportunities: worked vs missed.

The detector's whole job is to tell apart two things that look identical to
a vario — rising air you circled in, and rising air you flew through. These
tests build both situations explicitly.
"""
from __future__ import annotations

import numpy as np
import pytest

from flightdebrief.config import Config
from flightdebrief.opportunities import (
    cluster_repeat_encounters,
    find_opportunities,
)
from flightdebrief.parser import Fix, FixSeries
from flightdebrief.series import compute_series

BASELINE = -1.0  # a wing sinking at 1 m/s in still air


def straight_through_lift(
    lift_ms: float = 1.6, lift_duration: int = 20, pad: int = 40
) -> FixSeries:
    """Fly dead straight, passing through a patch of rising air.

    Vario = baseline sink + the air's rising rate, so inside the patch the
    wing sinks less (or climbs) without the pilot doing anything.
    """
    lat, lon, alt = 28.0, 83.0, 1500.0
    fixes = []
    profile = [0.0] * pad + [lift_ms] * lift_duration + [0.0] * pad
    for i, air in enumerate(profile):
        lat += 10.0 / 111195.0
        alt += BASELINE + air
        fixes.append(
            Fix(t_s=i, lat=lat, lon=lon, pressure_alt_m=alt, gnss_alt_m=alt, valid="A")
        )
    return FixSeries.from_fixes(fixes)


def circled_in_lift(lift_ms: float = 1.6, n_circles: int = 4) -> FixSeries:
    """Arrive straight, then circle in rising air, climbing."""
    lat0, lon0, radius = 28.0, 83.0, 0.0005
    step, period = 0.0001, 24
    alt = 1500.0
    fixes: list[Fix] = []
    t = 0
    # Approach the entry point (angle 0, due north of centre) heading east,
    # matching the circle's tangent there so there is no heading kink.
    for i in range(30, 0, -1):
        alt += BASELINE
        fixes.append(
            Fix(t_s=t, lat=lat0 + radius, lon=lon0 - step * i,
                pressure_alt_m=alt, gnss_alt_m=alt, valid="A")
        )
        t += 1
    for i in range(n_circles * period):
        angle = 2 * np.pi * i / period
        alt += BASELINE + lift_ms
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
    return FixSeries.from_fixes(fixes)


def detect(fixes: FixSeries, config: Config | None = None):
    config = config or Config()
    return find_opportunities(fixes, compute_series(fixes, config), config, BASELINE)


# --- missed -------------------------------------------------------------


def test_lift_flown_straight_through_is_missed():
    result = detect(straight_through_lift())
    assert result.summary.n_missed == 1
    assert result.summary.n_worked == 0
    missed = result.missed[0]
    assert missed.kind == "missed"
    assert missed.flew_straight_through
    assert abs(missed.degrees_turned) < 20


def test_missed_encounter_reports_the_air_not_the_wing():
    """The pilot's vario read about +0.6 m/s, but the air was rising at
    1.6 m/s -- the difference is the wing's own sink. Reporting the air is
    the point, since that's what a circle could have used."""
    result = detect(straight_through_lift(lift_ms=1.6))
    missed = result.missed[0]
    assert missed.airmass_lift_ms == pytest.approx(1.6, abs=0.25)
    assert missed.avg_vario_ms == pytest.approx(0.6, abs=0.25)


def test_weak_lift_below_the_margin_is_not_an_encounter():
    """0.3 m/s of rising air is under the 0.6 m/s margin -- not worth
    flagging as a missed opportunity."""
    assert detect(straight_through_lift(lift_ms=0.3)).summary.n_missed == 0


def test_brief_lift_below_the_duration_gate_is_ignored():
    """A 3 s blip is a bubble, not a thermal."""
    assert detect(straight_through_lift(lift_duration=3)).summary.n_missed == 0


def test_margin_and_duration_are_configurable():
    fixes = straight_through_lift(lift_ms=1.0, lift_duration=20)
    # 1.0 m/s of air clears a 0.6 margin but not a 1.5 one.
    assert detect(fixes, Config(missed_lift_margin_ms=0.6)).summary.n_missed == 1
    assert detect(fixes, Config(missed_lift_margin_ms=1.5)).summary.n_missed == 0
    # A 20 s encounter clears a 6 s gate but not a 30 s one.
    assert detect(fixes, Config(missed_lift_min_duration_s=30)).summary.n_missed == 0


def test_missed_height_estimate_is_lift_times_time():
    """An upper bound on what the lift might have been worth."""
    result = detect(straight_through_lift(lift_ms=1.5, lift_duration=20))
    # ~1.5 m/s over ~20 s is on the order of 30 m, allowing for smoothing
    # at the edges of the patch.
    assert 15 < result.summary.height_missed_estimate_m < 45


# --- worked -------------------------------------------------------------


def test_circling_in_lift_is_worked():
    result = detect(circled_in_lift())
    assert result.summary.n_worked >= 1
    assert result.summary.n_missed == 0
    worked = result.worked[0]
    assert worked.kind == "worked"
    assert worked.alt_change_m > 0
    assert abs(worked.degrees_turned) > 90
    assert not worked.flew_straight_through


def test_worked_encounter_records_the_height_gained():
    result = detect(circled_in_lift(lift_ms=1.6, n_circles=4))
    # 4 circles at 24 s each in 1.6 m/s of air, net +0.6 m/s after the
    # wing's own sink: roughly 55 m.
    assert result.summary.height_gained_worked_m == pytest.approx(55, abs=25)


def test_circling_that_loses_height_is_not_worked():
    """Turning in air that isn't rising enough to beat the wing's sink --
    the pilot circled but went down, so nothing was converted."""
    result = detect(circled_in_lift(lift_ms=0.65))
    assert result.summary.n_worked == 0


def test_worked_min_gain_is_configurable():
    # 1.6 m/s of air against a 1.0 m/s sink nets +0.6 m/s, so two 24 s
    # circles gain roughly 29 m.
    fixes = circled_in_lift(lift_ms=1.6, n_circles=2)
    assert detect(fixes, Config(worked_lift_min_gain_m=5)).summary.n_worked >= 1
    assert detect(fixes, Config(worked_lift_min_gain_m=500)).summary.n_worked == 0


# --- conversion rate ----------------------------------------------------


def test_conversion_rate_of_a_flight_that_worked_everything():
    assert detect(circled_in_lift()).summary.conversion_rate == pytest.approx(1.0)


def test_conversion_rate_of_a_flight_that_missed_everything():
    assert detect(straight_through_lift()).summary.conversion_rate == pytest.approx(0.0)


def test_conversion_rate_is_nan_when_no_lift_was_touched():
    """Never divide by zero encounters -- a flight in dead air has no
    conversion rate to report, which is different from a rate of zero."""
    result = detect(straight_through_lift(lift_ms=0.0))
    assert np.isnan(result.summary.conversion_rate)


def test_no_baseline_means_no_detection():
    """Without a measured neutral-glide sink there is nothing to compare
    the air against, so report nothing rather than guessing."""
    fixes = straight_through_lift()
    config = Config()
    result = find_opportunities(
        fixes, compute_series(fixes, config), config, float("nan")
    )
    assert result.summary.n_missed == 0
    assert result.summary.n_worked == 0


# --- repeat patches -----------------------------------------------------


def test_repeat_encounters_in_the_same_place_are_clustered():
    """The interpretation rule: one brush may be an unworkable bubble,
    three hits on the same patch is a real signal."""
    result = detect(straight_through_lift())
    one = result.missed[0]
    nearby = [one, one, one]  # same position three times
    clusters = cluster_repeat_encounters(nearby, radius_m=300.0)
    assert len(clusters) == 1
    assert len(clusters[0]) == 3


def test_encounters_far_apart_are_not_clustered():
    result = detect(straight_through_lift())
    one = result.missed[0]
    far = type(one)(**{**one.__dict__, "lat": one.lat + 0.05})
    assert cluster_repeat_encounters([one, far], radius_m=300.0) == []


def test_single_encounters_are_not_a_patch():
    result = detect(straight_through_lift())
    assert cluster_repeat_encounters(result.missed, radius_m=300.0) == []

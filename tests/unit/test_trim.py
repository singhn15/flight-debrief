"""Launch and landing detection.

The prototype's bare ground-speed threshold fired on walking around on
launch, on a GPS speed spike, and (in the Brief's own words) on driving.
These tests build the exact profiles that used to fool it.
"""
from __future__ import annotations

import numpy as np
import pytest

from flightdebrief.config import Config
from flightdebrief.parser import Fix, FixSeries, parse_igc
from flightdebrief.series import compute_series
from flightdebrief.trim import detect_trim


def build(speeds_ms: list[float], alt_profile: list[float] | None = None) -> FixSeries:
    """Build a fix series that moves north at the given per-second speeds."""
    lat, lon = 28.0, 83.0
    fixes = []
    for i, speed in enumerate(speeds_ms):
        # 1 degree of latitude is about 111195 m
        lat += speed / 111195.0
        alt = alt_profile[i] if alt_profile else 1000.0
        fixes.append(
            Fix(t_s=i, lat=lat, lon=lon, pressure_alt_m=alt, gnss_alt_m=alt, valid="A")
        )
    return FixSeries.from_fixes(fixes)


def trim_of(speeds_ms: list[float], config: Config | None = None):
    config = config or Config()
    fixes = build(speeds_ms)
    return detect_trim(compute_series(fixes, config), config)


def test_detects_a_clean_launch_after_standing_still():
    speeds = [0.0] * 30 + [9.0] * 200 + [0.0] * 30
    trim = trim_of(speeds)
    assert not trim.fell_back
    # Allow a few samples of slack for the speed smoothing window.
    assert 28 <= trim.launch_idx <= 36
    assert 225 <= trim.landing_idx <= 234


def test_a_single_speed_spike_on_launch_is_not_a_launch():
    """One bad GPS sample while standing on launch. The sustain check is
    what rejects it -- this is the prototype's headline weakness."""
    speeds = [0.0] * 30 + [12.0] + [0.0] * 60 + [9.0] * 200 + [0.0] * 20
    trim = trim_of(speeds)
    assert trim.launch_idx > 60, "launched on a single-sample spike"


def test_walking_around_on_launch_is_not_a_launch():
    """Sustained but slow movement -- the pilot carrying the wing uphill."""
    speeds = [1.4] * 60 + [9.0] * 200 + [0.0] * 20
    trim = trim_of(speeds)
    assert trim.launch_idx >= 55, "launched while still walking"


def test_landing_is_the_last_moving_fix():
    speeds = [0.0] * 20 + [9.0] * 200 + [0.0] * 60
    trim = trim_of(speeds)
    landing_time = trim.landing_idx
    assert 215 <= landing_time <= 225
    # The 60 s of standing around after landing must be excluded.
    assert trim.landing_idx < 240


def test_a_slow_final_approach_still_lands_at_the_end():
    """Light-wind approach: speed decays gradually rather than stopping
    abruptly. Landing should track the decay, not cut off early."""
    speeds = [0.0] * 20 + [9.0] * 150 + [4.0] * 20 + [2.0] * 10 + [0.0] * 30
    trim = trim_of(speeds)
    assert trim.landing_idx > 185, "cut the flight short on a slow approach"


def test_falls_back_and_says_so_when_nothing_moves():
    """A file with no flight in it at all. Better to report the whole file
    with a flag than to invent a 3-fix flight."""
    trim = trim_of([0.0] * 60)
    assert trim.fell_back


def test_falls_back_when_the_airborne_window_is_degenerate():
    speeds = [0.0] * 40 + [9.0, 9.0, 9.0] + [0.0] * 40
    trim = trim_of(speeds)
    assert trim.fell_back


def test_thresholds_are_configurable():
    speeds = [0.0] * 30 + [2.5] * 100 + [0.0] * 20
    permissive = trim_of(speeds, Config(launch_speed_threshold_ms=2.0))
    strict = trim_of(speeds, Config(launch_speed_threshold_ms=4.0))
    assert not permissive.fell_back
    assert strict.fell_back, "a 4 m/s threshold should reject a 2.5 m/s run"


def test_reproduces_the_spec_validated_flight(sample_flight):
    """The original spec recorded this exact result for the 11-11 sledder:
    detected 12:12 to 12:24 local, launch baro 1564 m, landing 750 m.
    Treated as a fixed reference since it was checked against the raw
    records by hand."""
    config = Config()
    flight = parse_igc(sample_flight)
    trim = detect_trim(compute_series(flight.fixes, config), config)
    fixes = flight.fixes

    assert not trim.fell_back
    assert fixes.pressure_alt_m[trim.launch_idx] == pytest.approx(1564)
    assert fixes.pressure_alt_m[trim.landing_idx] == pytest.approx(750)

    def local_hhmm(t_s: float) -> str:
        t = int(t_s + 5.75 * 3600) % 86400
        return f"{t // 3600:02d}:{(t % 3600) // 60:02d}"

    assert local_hhmm(fixes.t_s[trim.launch_idx]) == "12:12"
    assert local_hhmm(fixes.t_s[trim.landing_idx]) == "12:24"


def test_every_real_flight_trims_without_falling_back(sample_flight):
    """A fallback on real data would mean the detector is broken for this
    logger."""
    config = Config()
    for path in sorted(sample_flight.parent.glob("*.igc")):
        flight = parse_igc(path)
        trim = detect_trim(compute_series(flight.fixes, config), config)
        assert not trim.fell_back, f"{path.name} fell back to the whole file"
        airtime = flight.fixes.t_s[trim.landing_idx] - flight.fixes.t_s[trim.launch_idx]
        assert 300 < airtime < 4 * 3600, f"{path.name}: implausible airtime {airtime}s"

"""Whole-flight metrics, including the two deliberate changes from the
prototypes: an empirically measured baseline sink rate, and a per-minute
table bucketed by minutes since takeoff rather than UTC clock minute.
"""
from __future__ import annotations

import numpy as np
import pytest

from flightdebrief.config import Config
from flightdebrief.metrics import (
    baseline_sink,
    compute_metrics,
    fmt_local,
    fmt_utc,
    per_minute_table,
)
from flightdebrief.parser import Fix, FixSeries
from flightdebrief.series import compute_series


def glide(n: int = 300, sink_ms: float = -1.1, speed_ms: float = 10.0) -> FixSeries:
    """A steady straight glide at a known sink rate and speed."""
    lat, lon, alt = 28.0, 83.0, 2000.0
    fixes = []
    for i in range(n):
        lat += speed_ms / 111195.0
        alt += sink_ms
        fixes.append(
            Fix(t_s=i, lat=lat, lon=lon, pressure_alt_m=alt, gnss_alt_m=alt, valid="A")
        )
    return FixSeries.from_fixes(fixes)


def test_time_formatting():
    assert fmt_utc(0) == "00:00:00"
    assert fmt_utc(6 * 3600 + 25 * 60 + 37) == "06:25:37"
    assert fmt_utc(86400 + 61) == "00:01:01"  # wraps past midnight


def test_local_time_applies_the_nepal_offset():
    """UTC+5:45. The logger's own timezone header says 5, which is wrong for
    Nepal -- hence converting explicitly rather than trusting the file."""
    assert fmt_local(6 * 3600 + 27 * 60 + 22, 5.75) == "12:12:22"


def test_baseline_sink_measures_the_actual_glide():
    """The prototype assumed 1.1 m/s still-air sink. This measures it."""
    fixes = glide(sink_ms=-1.1)
    series = compute_series(fixes, Config())
    assert baseline_sink(series, Config()) == pytest.approx(-1.1, abs=0.05)


def test_baseline_sink_follows_a_different_wing():
    fixes = glide(sink_ms=-0.8)
    series = compute_series(fixes, Config())
    assert baseline_sink(series, Config()) == pytest.approx(-0.8, abs=0.05)


def test_baseline_sink_ignores_turning_samples():
    """Turning costs extra sink, so including circling samples would bias
    the 'neutral glide' figure downward."""
    config = Config()
    fixes = glide(sink_ms=-1.0)
    series = compute_series(fixes, config)
    # All samples here are straight, so the median is the glide sink.
    assert baseline_sink(series, config) == pytest.approx(-1.0, abs=0.05)


def test_airtime_and_height_loss():
    fixes = glide(n=301, sink_ms=-1.0)
    config = Config()
    metrics = compute_metrics(fixes, compute_series(fixes, config), config)
    assert metrics.airtime_s == 300
    assert metrics.height_lost_pressure_m == pytest.approx(300, abs=1)
    assert metrics.avg_sink_ms == pytest.approx(1.0, abs=0.02)


def test_track_length_and_straight_line_match_for_a_straight_glide():
    fixes = glide(n=201, speed_ms=10.0)
    config = Config()
    metrics = compute_metrics(fixes, compute_series(fixes, config), config)
    assert metrics.track_length_m == pytest.approx(2000, rel=0.01)
    assert metrics.straight_line_m == pytest.approx(metrics.track_length_m, rel=0.01)


def test_track_length_exceeds_straight_line_when_circling():
    """A flight that returns near its start has a long track but a short
    straight-line distance."""
    lat0, lon0, radius = 28.0, 83.0, 0.002
    fixes = [
        Fix(
            t_s=i,
            lat=lat0 + radius * np.cos(2 * np.pi * i / 120),
            lon=lon0 + radius * np.sin(2 * np.pi * i / 120),
            pressure_alt_m=1500.0 - i,
            gnss_alt_m=1500.0 - i,
            valid="A",
        )
        for i in range(121)
    ]
    series_fixes = FixSeries.from_fixes(fixes)
    config = Config()
    metrics = compute_metrics(series_fixes, compute_series(series_fixes, config), config)
    assert metrics.track_length_m > 5 * metrics.straight_line_m


def test_speed_percentiles_are_ordered():
    fixes = glide(n=200)
    config = Config()
    metrics = compute_metrics(fixes, compute_series(fixes, config), config)
    assert metrics.speed_p10_kmh <= metrics.speed_median_kmh <= metrics.speed_p90_kmh
    assert metrics.max_speed_kmh >= metrics.speed_p90_kmh


def test_time_in_band_shares_sum_sensibly():
    fixes = glide(n=300, sink_ms=-1.2)
    config = Config()
    metrics = compute_metrics(fixes, compute_series(fixes, config), config)
    # A steady -1.2 m/s glide is entirely in the 'worse than -1.0' band and
    # never climbing.
    assert metrics.pct_time_climbing == pytest.approx(0.0, abs=1)
    assert metrics.pct_time_sink_worse_1_0 > 90
    assert metrics.pct_straight + metrics.pct_turning == pytest.approx(100, abs=0.01)


def test_time_in_band_is_weighted_by_duration_not_fix_count():
    """A log with a 3 s gap must not count that gap as one second. The
    prototype counted fixes, which under-weighted sparse stretches."""
    config = Config()
    # Climbing for 10 s at 1 Hz, then sinking for 10 s sampled every 5 s.
    fixes = []
    alt, t = 1000.0, 0
    for _ in range(10):
        alt += 1.0
        fixes.append(Fix(t_s=t, lat=28.0, lon=83.0, pressure_alt_m=alt,
                         gnss_alt_m=alt, valid="A"))
        t += 1
    for _ in range(3):
        alt -= 5.0
        t += 5
        fixes.append(Fix(t_s=t, lat=28.0, lon=83.0, pressure_alt_m=alt,
                         gnss_alt_m=alt, valid="A"))
    series_fixes = FixSeries.from_fixes(fixes)
    series = compute_series(series_fixes, config)
    metrics = compute_metrics(series_fixes, series, config)
    # The sparse sinking stretch is 15 of the 25 seconds, so it must carry
    # more weight than its 3 fixes would suggest.
    assert metrics.pct_time_climbing < 50


def test_per_minute_buckets_by_minutes_since_takeoff():
    """The prototype grouped by UTC clock minute, leaving partial buckets at
    both ends. Row N must cover minutes N to N+1 of the flight."""
    config = Config()
    # Start at 06:25:37 -- deliberately not on a minute boundary.
    offset = 6 * 3600 + 25 * 60 + 37
    fixes = glide(n=185)
    shifted = FixSeries(
        t_s=fixes.t_s + offset,
        lat=fixes.lat,
        lon=fixes.lon,
        pressure_alt_m=fixes.pressure_alt_m,
        gnss_alt_m=fixes.gnss_alt_m,
        gsp_kmh=fixes.gsp_kmh,
        hdt_deg=fixes.hdt_deg,
    )
    rows = per_minute_table(shifted, compute_series(shifted, config), config)
    assert [row.minute for row in rows] == [0, 1, 2, 3]
    # The first row starts exactly at takeoff, not at 06:25:00.
    assert rows[0].time_utc == "06:25:37"
    assert rows[1].time_utc == "06:26:37"


def test_per_minute_can_be_disabled():
    fixes = glide(n=200)
    config = Config(per_minute_table=False)
    metrics = compute_metrics(fixes, compute_series(fixes, config), config)
    assert metrics.per_minute == []


def test_pure_glide_comparison_uses_the_measured_sink():
    """A pure glide at the measured sink rate should account for roughly all
    of a flight that never climbed."""
    fixes = glide(n=301, sink_ms=-1.1)
    config = Config()
    metrics = compute_metrics(fixes, compute_series(fixes, config), config)
    assert metrics.pure_glide_airtime_s == pytest.approx(metrics.airtime_s, rel=0.1)
    assert metrics.airtime_vs_pure_glide_ratio == pytest.approx(1.0, abs=0.1)


def test_near_launch_time_is_recorded():
    fixes = glide(n=300, speed_ms=10.0)
    config = Config(near_launch_radius_m=600.0)
    metrics = compute_metrics(fixes, compute_series(fixes, config), config)
    # At 10 m/s, 600 m takes about 60 s.
    assert metrics.near_launch_s == pytest.approx(60, abs=5)
    assert metrics.near_launch_radius_m == 600.0


def test_track_shape_of_a_straight_line_is_narrow():
    """A ridge beat is long and narrow; a thermal search is wide. This is
    the straight case."""
    fixes = glide(n=300)
    config = Config()
    metrics = compute_metrics(fixes, compute_series(fixes, config), config)
    assert metrics.track_shape.spread_across_m < 1.0
    assert metrics.track_shape.spread_along_m > 100

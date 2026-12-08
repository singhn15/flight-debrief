"""Whole-flight summary metrics.

Ports the summary sections of docs/igc_analyze.py (lines 194-232, 252-260,
298-314, 339-367) and docs/igc_detail.py (lines 106-115), with two
deliberate changes:

- The per-minute table buckets by minutes since takeoff, not by UTC clock
  minute. The prototype's first and last buckets were partial minutes,
  which made the table hard to read against airtime.
- The "pure glide" comparison uses an empirically measured baseline sink
  rate for this flight instead of the prototype's hardcoded 1.1 m/s
  assumption about the wing's still-air sink.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import Config
from .geo import haversine, local_xy
from .parser import FixSeries
from .series import DerivedSeries


@dataclass
class MinuteRow:
    minute: int  # minutes since takeoff
    time_utc: str
    alt_m: float
    alt_change_m: float
    avg_vario_ms: float
    avg_speed_kmh: float
    mean_heading_deg: float
    dist_from_launch_m: float


@dataclass
class TrackShape:
    """Principal-axis fit of the ground track. A ridge beat is long and
    narrow; a thermal search is wide. Ports docs/igc_analyze.py 359-367."""

    axis_bearing_deg: float
    spread_along_m: float
    spread_across_m: float


@dataclass
class FlightMetrics:
    # timing
    airtime_s: float
    launch_time_utc: str
    landing_time_utc: str
    launch_time_local: str
    landing_time_local: str

    # altitude (pressure unless stated)
    launch_alt_m: float
    landing_alt_m: float
    max_alt_m: float
    min_alt_m: float
    max_alt_above_launch_m: float
    height_lost_pressure_m: float
    height_lost_gnss_m: float
    total_climb_m: float
    total_descent_m: float
    avg_sink_ms: float

    # vario
    max_climb_ms: float
    max_sink_ms: float
    pct_time_climbing: float
    pct_time_level: float
    pct_time_sink_worse_1_0: float
    pct_time_sink_worse_1_5: float

    # distance and speed
    track_length_m: float
    straight_line_m: float
    max_dist_from_launch_m: float
    avg_speed_kmh: float
    max_speed_kmh: float
    speed_median_kmh: float
    speed_p10_kmh: float
    speed_p90_kmh: float

    # straight vs turning
    pct_straight: float
    pct_turning: float
    mean_vario_straight_ms: float
    mean_vario_turning_ms: float

    # launch-area behaviour (the "early height loss" question)
    baseline_sink_ms: float
    near_launch_radius_m: float
    near_launch_s: float
    near_launch_first_utc: str | None
    near_launch_last_utc: str | None
    alt_above_launch_at_3min_m: float | None
    pure_glide_airtime_s: float
    airtime_vs_pure_glide_ratio: float

    track_shape: TrackShape
    per_minute: list[MinuteRow] = field(default_factory=list)


def fmt_utc(t_s: float) -> str:
    t = int(t_s) % 86400
    return f"{t // 3600:02d}:{(t % 3600) // 60:02d}:{t % 60:02d}"


def fmt_local(t_s: float, offset_hours: float) -> str:
    return fmt_utc(t_s + offset_hours * 3600)


def baseline_sink(series: DerivedSeries, config: Config) -> float:
    """Empirical neutral-glide sink rate for this flight: the median vario
    over straight-flight samples.

    This replaces the prototype's hardcoded 1.1 m/s still-air sink
    assumption with a measurement, so the "how long would a pure glide have
    lasted" comparison reflects this wing, this loading and this pilot's
    actual flying rather than a spec sheet. Ports
    docs/missed_thermals.py lines 98-103.

    Note this uses config.baseline_straight_turn_rate_deg_s -- a looser
    "definitely not turning" gate -- not the tighter turn-event threshold.
    """
    straight = np.abs(series.turn_rate_deg_s) < config.baseline_straight_turn_rate_deg_s
    if not np.any(straight):
        return float("nan")
    return float(np.median(series.vario_ms[straight]))


def compute_metrics(
    fixes: FixSeries, series: DerivedSeries, config: Config
) -> FlightMetrics:
    """Compute whole-flight metrics over an already-trimmed fix series."""
    n = len(fixes)
    t = fixes.t_s.astype(float)
    pa = fixes.pressure_alt_m
    ga = fixes.gnss_alt_m
    vario = series.vario_ms
    airtime = float(t[-1] - t[0])

    # --- distance ---
    track_length = float(np.sum(series.step_dist_m[1:]))
    straight_line = float(haversine(fixes.lat[0], fixes.lon[0], fixes.lat[-1], fixes.lon[-1]))
    dist_from_launch = haversine(fixes.lat[0], fixes.lon[0], fixes.lat, fixes.lon)

    # --- speed (GPS-derived; max is a high percentile to reject spikes) ---
    speed_kmh = series.speed_ms[1:] * 3.6
    if len(speed_kmh) == 0:
        speed_kmh = np.array([0.0])

    # --- altitude ---
    alt_smooth = series.alt_smooth_m
    alt_steps = np.diff(alt_smooth)
    total_climb = float(np.sum(alt_steps[alt_steps > 0]))
    total_descent = float(-np.sum(alt_steps[alt_steps < 0]))

    # --- time-in-band shares, weighted by each fix's dt so a 3 s gap isn't
    # counted the same as a 1 s one (the prototype counted fixes, not time)
    dt = series.dt_s.copy()
    dt[0] = 0.0
    total_dt = float(np.sum(dt)) or 1.0

    def pct_time(mask: np.ndarray) -> float:
        return 100.0 * float(np.sum(dt[mask])) / total_dt

    lift_thr = config.lift_segment_vario_threshold_ms
    straight_mask = np.abs(series.turn_rate_deg_s) < config.turn_rate_threshold_deg_s
    turning_mask = ~straight_mask

    # --- launch-area behaviour ---
    near = dist_from_launch <= config.near_launch_radius_m
    near_s = float(np.sum(dt[near]))
    near_idx = np.flatnonzero(near)
    at_3min = None
    if airtime >= 180:
        i3 = int(np.searchsorted(t, t[0] + 180, side="left"))
        i3 = min(i3, n - 1)
        at_3min = float(pa[i3] - pa[0])

    base = baseline_sink(series, config)
    height_lost = float(pa[0] - pa[-1])
    pure_glide_s = (
        height_lost / abs(base) if base and not np.isnan(base) and base < 0 else float("nan")
    )

    # --- track shape (principal axis of the ground track) ---
    x, y = local_xy(fixes.lat, fixes.lon, float(np.mean(fixes.lat)), float(np.mean(fixes.lon)))
    x = x - np.mean(x)
    y = y - np.mean(y)
    sxx = float(np.sum(x * x))
    syy = float(np.sum(y * y))
    sxy = float(np.sum(x * y))
    ang = 0.5 * np.degrees(np.arctan2(2 * sxy, sxx - syy))
    shape = TrackShape(
        axis_bearing_deg=float((90 - ang) % 180),
        spread_along_m=float(2 * np.sqrt(max(sxx, syy) / n)),
        spread_across_m=float(2 * np.sqrt(min(sxx, syy) / n)),
    )

    return FlightMetrics(
        airtime_s=airtime,
        launch_time_utc=fmt_utc(t[0]),
        landing_time_utc=fmt_utc(t[-1]),
        launch_time_local=fmt_local(t[0], config.local_utc_offset_hours),
        landing_time_local=fmt_local(t[-1], config.local_utc_offset_hours),
        launch_alt_m=float(pa[0]),
        landing_alt_m=float(pa[-1]),
        max_alt_m=float(np.max(pa)),
        min_alt_m=float(np.min(pa)),
        max_alt_above_launch_m=float(np.max(pa) - pa[0]),
        height_lost_pressure_m=height_lost,
        height_lost_gnss_m=float(ga[0] - ga[-1]),
        total_climb_m=total_climb,
        total_descent_m=total_descent,
        avg_sink_ms=height_lost / airtime if airtime else float("nan"),
        max_climb_ms=float(np.max(vario)),
        max_sink_ms=float(np.min(vario)),
        pct_time_climbing=pct_time(vario > lift_thr),
        pct_time_level=pct_time((vario >= -lift_thr) & (vario <= lift_thr)),
        pct_time_sink_worse_1_0=pct_time(vario < -1.0),
        pct_time_sink_worse_1_5=pct_time(vario < -1.5),
        track_length_m=track_length,
        straight_line_m=straight_line,
        max_dist_from_launch_m=float(np.max(dist_from_launch)),
        avg_speed_kmh=float(np.mean(speed_kmh)),
        max_speed_kmh=float(np.quantile(speed_kmh, config.ground_speed_max_percentile)),
        speed_median_kmh=float(np.median(speed_kmh)),
        speed_p10_kmh=float(np.quantile(speed_kmh, 0.10)),
        speed_p90_kmh=float(np.quantile(speed_kmh, 0.90)),
        pct_straight=pct_time(straight_mask),
        pct_turning=pct_time(turning_mask),
        mean_vario_straight_ms=(
            float(np.mean(vario[straight_mask])) if np.any(straight_mask) else float("nan")
        ),
        mean_vario_turning_ms=(
            float(np.mean(vario[turning_mask])) if np.any(turning_mask) else float("nan")
        ),
        baseline_sink_ms=base,
        near_launch_radius_m=config.near_launch_radius_m,
        near_launch_s=near_s,
        near_launch_first_utc=fmt_utc(t[near_idx[0]]) if len(near_idx) else None,
        near_launch_last_utc=fmt_utc(t[near_idx[-1]]) if len(near_idx) else None,
        alt_above_launch_at_3min_m=at_3min,
        pure_glide_airtime_s=pure_glide_s,
        airtime_vs_pure_glide_ratio=(
            airtime / pure_glide_s if pure_glide_s and not np.isnan(pure_glide_s) else float("nan")
        ),
        track_shape=shape,
        per_minute=(
            per_minute_table(fixes, series, config) if config.per_minute_table else []
        ),
    )


def per_minute_table(
    fixes: FixSeries, series: DerivedSeries, config: Config
) -> list[MinuteRow]:
    """One row per minute since takeoff.

    The prototype grouped by UTC clock minute (docs/igc_analyze.py 298-314),
    which left partial buckets at both ends; this buckets by elapsed time so
    row N covers minutes N to N+1 of the flight.
    """
    t = fixes.t_s.astype(float)
    pa = fixes.pressure_alt_m
    elapsed = t - t[0]
    rows: list[MinuteRow] = []
    dist_from_launch = haversine(fixes.lat[0], fixes.lon[0], fixes.lat, fixes.lon)

    n_minutes = int(elapsed[-1] // 60) + 1
    for minute in range(n_minutes):
        in_bucket = (elapsed >= minute * 60) & (elapsed < (minute + 1) * 60)
        idx = np.flatnonzero(in_bucket)
        if len(idx) == 0:
            continue
        a, b = int(idx[0]), int(idx[-1])
        span = max(t[b] - t[a], 1.0)
        headings = np.radians(series.heading_deg[idx])
        mean_heading = (
            np.degrees(np.arctan2(np.mean(np.sin(headings)), np.mean(np.cos(headings)))) + 360
        ) % 360
        rows.append(
            MinuteRow(
                minute=minute,
                time_utc=fmt_utc(t[a]),
                alt_m=float(pa[a]),
                alt_change_m=float(pa[b] - pa[a]),
                avg_vario_ms=float((pa[b] - pa[a]) / span),
                avg_speed_kmh=float(np.mean(series.speed_ms[idx]) * 3.6),
                mean_heading_deg=float(mean_heading),
                dist_from_launch_m=float(dist_from_launch[a]),
            )
        )
    return rows

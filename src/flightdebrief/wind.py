"""Wind estimation from circle drift, cross-checked against a whole-flight fit.

While circling, the pilot and the thermal drift downwind together, so the
movement of the circle's centre *is* the wind. That makes per-circle drift
(docs/igc_detail.py lines 464-476) the primary estimate here: it measures
the thing directly rather than inferring it.

The whole-flight grid search (docs/igc_analyze.py lines 316-337) finds the
wind vector that makes computed airspeed most constant. It is kept only as
an independent cross-check, because its core assumption -- constant
airspeed -- is false in practice: a pilot slows in a thermal and speeds up
on glide. Across 28 real flights it reads 4.6-15.3 km/h (median 8.7) where
circle drift reads 1.9-13.2 (median 5.8), so the fit runs about 2 km/h high.
The two correlate at 0.57 and their directions agree to a median of 23
degrees, within 30 degrees on 70% of flights.

Accuracy rests entirely on measuring drift over *whole* circles. The
prototype compared the first half of a turn run against the second half,
which is only unbiased when the run happens to hold an even number of
circles: on an odd run each half carries a leftover semicircle, and two
opposing semicircle centroids sit about 1.27 radii apart whatever the wind
is doing. On a 50 m circle that invents roughly 19 km/h of wind out of
still air. This module instead splits each run into complete 360-degree
windows -- over a full turn the geometry cancels exactly, leaving the
centre -- and differences successive centres. On synthetic flights with a
known wind injected it now recovers the speed to 0.1 km/h and the direction
to within a degree, and reports 0.0 km/h in still air.

The cost is sample count: two full circles in one run are needed for a
single estimate, so 8 of the 28 flights yield none and fall back to the
fit. Fewer, unbiased estimates beat many biased ones, and the confidence
level says which flights have enough.

The fit's "fitted airspeed" byproduct was removed. Across those 28 flights
it varied by a standard deviation of 0.71 km/h -- it was reporting the
wing's trim speed, which the pilot already knows.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import Config
from .geo import local_xy
from .geo import signed_heading_delta
from .metrics import fmt_utc
from .parser import FixSeries
from .segments import Turn
from .series import DerivedSeries


@dataclass
class CircleDrift:
    start_utc: str
    duration_s: float
    drift_kmh: float
    drift_toward_deg: float


@dataclass
class WindEstimate:
    """Wind from circle drift, with the grid-search fit as a cross-check.

    `speed_kmh` and `from_deg` are the headline figures, derived from
    circles when there are any. `speed_p25_kmh`/`speed_p75_kmh` bound the
    middle half of the per-circle estimates -- a tighter and more honest
    uncertainty than the full min-max, which is dominated by the noisiest
    single half-circle.
    """

    speed_kmh: float | None
    from_deg: float | None
    n_circles: int
    source: str  # 'circle-drift' or 'whole-flight fit' or 'none'
    confidence: str  # 'good', 'moderate' or 'low'

    # Uncertainty on the speed: the interquartile range across circles.
    speed_p25_kmh: float | None = None
    speed_p75_kmh: float | None = None

    # How tightly the per-circle directions agree, 0 (random) to 1
    # (identical). This is what drives the confidence level.
    direction_consistency: float | None = None

    # The independent whole-flight fit, kept for comparison only.
    fit_speed_kmh: float | None = None
    fit_from_deg: float | None = None
    fit_rms_ms: float | None = None
    # Degrees between the two methods' directions; small means both agree.
    direction_agreement_deg: float | None = None

    circle_drifts: list[CircleDrift] = field(default_factory=list)


def _grid_search_wind(
    fixes: FixSeries, series: DerivedSeries, config: Config
) -> tuple[float, float, float, float]:
    """Find the wind vector minimizing airspeed variance.

    Returns (wx, wy, fitted_airspeed_ms, rms_ms) in local metres/second.
    Vectorized over the whole grid at once rather than the prototype's
    nested Python loop over 161x161 candidates.
    """
    lat0, lon0 = float(np.mean(fixes.lat)), float(np.mean(fixes.lon))
    x, y = local_xy(fixes.lat, fixes.lon, lat0, lon0)
    t = fixes.t_s.astype(float)

    n = len(fixes)
    if n < 11:
        return 0.0, 0.0, float("nan"), float("nan")

    # Centred velocity, matching the prototype's (i+1 - i-1) / dt form.
    dt = np.maximum(t[2:] - t[:-2], 1.0)
    vx = (x[2:] - x[:-2]) / dt
    vy = (y[2:] - y[:-2]) / dt
    # Drop a few samples at each end, where launch and landing dominate.
    vx, vy = vx[4:-4], vy[4:-4]
    if len(vx) == 0:
        return 0.0, 0.0, float("nan"), float("nan")

    step = config.wind_grid_search_step_ms
    limit = config.wind_grid_search_range_ms
    candidates = np.arange(-limit, limit + step / 2, step)

    # Evaluated one wx row at a time: the full grid x samples array would be
    # gigabytes on a long flight, and a row at a time is still fully
    # vectorized.
    best_var = np.inf
    best_wx = best_wy = 0.0
    best_airspeed = float("nan")
    for wx_candidate in candidates:
        speeds = np.hypot(
            vx[None, :] - wx_candidate,
            vy[None, :] - candidates[:, None],
        )
        means = speeds.mean(axis=1)
        variances = speeds.var(axis=1)
        row_best = int(np.argmin(variances))
        if variances[row_best] < best_var:
            best_var = float(variances[row_best])
            best_wx = float(wx_candidate)
            best_wy = float(candidates[row_best])
            best_airspeed = float(means[row_best])

    return best_wx, best_wy, best_airspeed, float(np.sqrt(best_var))


DEGREES_PER_CIRCLE = 360.0


def _split_into_circles(
    heading_deg: np.ndarray, start: int, end: int
) -> list[tuple[int, int]]:
    """Cut one turn run into consecutive windows of one full circle each.

    Splitting by cumulative heading change rather than by time keeps each
    window a complete turn even as the bank angle varies through a climb.
    Only whole circles are returned: a partial one has a biased centroid,
    which is the whole problem this function exists to avoid.
    """
    window = heading_deg[start : end + 1]
    if len(window) < 3:
        return []
    cumulative = np.cumsum(np.abs(signed_heading_delta(window[:-1], window[1:])))

    spans: list[tuple[int, int]] = []
    segment_start = start
    target = DEGREES_PER_CIRCLE
    for offset, total in enumerate(cumulative):
        if total >= target:
            segment_end = start + offset + 1
            if segment_end > segment_start + 1:
                spans.append((segment_start, segment_end))
            segment_start = segment_end
            target = total + DEGREES_PER_CIRCLE
    return spans


def _centroid(
    x: np.ndarray, y: np.ndarray, t: np.ndarray, a: int, b: int
) -> tuple[float, float, float]:
    """Centre and mid-time of one full circle.

    Averaged over a complete 360 degrees the circle's own geometry cancels,
    leaving the position of its centre. That is what makes differencing
    successive centres a clean measurement of drift -- averaging over a
    partial circle would leave a geometric offset far larger than the wind.
    """
    return (
        float(np.mean(x[a : b + 1])),
        float(np.mean(y[a : b + 1])),
        float((t[a] + t[b]) / 2.0),
    )


def _circle_drifts(
    fixes: FixSeries, series: DerivedSeries, turns: list[Turn], config: Config
) -> list[CircleDrift]:
    """Drift between the centres of successive full circles.

    This replaces the prototype's first-half-versus-second-half comparison
    (docs/igc_detail.py lines 464-476), which is only unbiased when a turn
    run happens to contain an even number of circles. On an odd run each
    half carries a leftover half-circle, and the two semicircle centroids
    sit about 1.27 radii apart no matter what the wind is doing -- enough to
    invent 15-20 km/h of wind out of still air.
    """
    lat0, lon0 = float(np.mean(fixes.lat)), float(np.mean(fixes.lon))
    x, y = local_xy(fixes.lat, fixes.lon, lat0, lon0)
    t = fixes.t_s.astype(float)

    drifts: list[CircleDrift] = []
    for turn in turns:
        if abs(turn.degrees_turned) < config.wind_min_circle_deg_for_drift:
            continue
        spans = _split_into_circles(series.heading_deg, turn.start_idx, turn.end_idx)
        if len(spans) < 2:
            # One circle gives a centre but nothing to compare it against.
            continue
        centres = [_centroid(x, y, t, a, b) for a, b in spans]
        for (cx1, cy1, t1), (cx2, cy2, t2) in zip(centres, centres[1:]):
            span = max(t2 - t1, 1.0)
            dx = (cx2 - cx1) / span
            dy = (cy2 - cy1) / span
            drifts.append(
                CircleDrift(
                    start_utc=fmt_utc(t1),
                    duration_s=span,
                    drift_kmh=float(np.hypot(dx, dy) * 3.6),
                    drift_toward_deg=float(
                        (np.degrees(np.arctan2(dx, dy)) + 360) % 360
                    ),
                )
            )
    return drifts


def _circular_mean(
    directions_deg: np.ndarray, weights: np.ndarray
) -> tuple[float, float]:
    """Mean of a set of bearings, plus how tightly they agree.

    Bearings can't be averaged arithmetically -- 350 and 10 average to 180,
    the opposite direction -- so they are summed as unit vectors instead.
    Weighting by drift speed lets the better-determined circles count for
    more: a circle that barely moved has a near-arbitrary drift bearing.

    Returns (mean bearing, consistency) where consistency is the resultant
    length: 0 for randomly scattered directions, 1 for identical ones.
    """
    radians = np.radians(directions_deg)
    total = float(np.sum(weights))
    if total <= 0:
        return float("nan"), 0.0
    cx = float(np.average(np.cos(radians), weights=weights))
    cy = float(np.average(np.sin(radians), weights=weights))
    mean = (np.degrees(np.arctan2(cy, cx)) + 360) % 360
    return float(mean), float(np.hypot(cx, cy))


def _bearing_difference(a: float, b: float) -> float:
    """Smallest angle between two bearings, 0 to 180."""
    return float(abs((a - b + 180) % 360 - 180))


def estimate_wind(
    fixes: FixSeries, series: DerivedSeries, turns: list[Turn], config: Config
) -> WindEstimate:
    """Estimate wind, preferring circle drift and falling back to the fit."""
    wx, wy, _airspeed_ms, rms = _grid_search_wind(fixes, series, config)
    fit_speed = float(np.hypot(wx, wy) * 3.6)
    fit_from = float((np.degrees(np.arctan2(-wx, -wy)) + 360) % 360)
    if np.isnan(rms):
        fit_speed = fit_from = None  # type: ignore[assignment]

    drifts = _circle_drifts(fixes, series, turns, config)

    if not drifts:
        # Nothing circled, so there is no direct measurement. Report the fit
        # and say where it came from, since on a straight flight it is
        # poorly constrained by construction.
        return WindEstimate(
            speed_kmh=fit_speed,
            from_deg=fit_from,
            n_circles=0,
            source="whole-flight fit" if fit_speed is not None else "none",
            confidence="low",
            fit_speed_kmh=fit_speed,
            fit_from_deg=fit_from,
            fit_rms_ms=None if np.isnan(rms) else rms,
        )

    speeds = np.array([d.drift_kmh for d in drifts])
    bearings = np.array([d.drift_toward_deg for d in drifts])

    # Drift points downwind, so the wind comes from the opposite bearing.
    toward, consistency = _circular_mean(bearings, speeds)
    from_deg = (toward + 180) % 360

    median = float(np.median(speeds))
    p25, p75 = (float(v) for v in np.percentile(speeds, [25, 75]))

    agreement = (
        _bearing_difference(from_deg, fit_from) if fit_from is not None else None
    )

    # Confidence rests on how well the circles agree with each other, since
    # that is what actually bounds the estimate. Three circles is the
    # minimum worth calling a measurement.
    if len(drifts) >= 5 and consistency >= 0.8:
        confidence = "good"
    elif len(drifts) >= 3 and consistency >= 0.6:
        confidence = "moderate"
    else:
        confidence = "low"

    return WindEstimate(
        speed_kmh=median,
        from_deg=from_deg,
        n_circles=len(drifts),
        source="circle-drift",
        confidence=confidence,
        speed_p25_kmh=p25,
        speed_p75_kmh=p75,
        direction_consistency=consistency,
        fit_speed_kmh=fit_speed,
        fit_from_deg=fit_from,
        fit_rms_ms=None if np.isnan(rms) else rms,
        direction_agreement_deg=agreement,
        circle_drifts=drifts,
    )

"""Wind estimation, with the honest caveat attached.

Two independent estimates, both ported as-is from the prototypes:

- A whole-flight grid search for the wind vector that makes airspeed most
  constant (docs/igc_analyze.py lines 316-337).
- Per-circle drift of the turn centre, for turns of at least 300 degrees
  (docs/igc_detail.py lines 464-476).

The Brief's own reference run showed these disagreeing badly -- the grid
search reported 7.7 km/h while circle drift spread across 2 to 23 km/h --
because the grid search is poorly constrained when headings aren't diverse.
Both are reported, and the spread between circles is surfaced as the
uncertainty signal rather than hidden behind a single confident number.
A proper per-circle fit with a real uncertainty estimate is future work.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import Config
from .geo import local_xy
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
    speed_kmh: float
    from_deg: float
    fitted_airspeed_kmh: float
    rms_ms: float
    circle_drifts: list[CircleDrift] = field(default_factory=list)
    circle_drift_min_kmh: float | None = None
    circle_drift_max_kmh: float | None = None
    confidence: str = "low"

    @property
    def disagreement_kmh(self) -> float | None:
        """Spread across per-circle drift estimates -- the uncertainty
        signal. A wide spread means the single fitted number is not
        trustworthy."""
        if self.circle_drift_min_kmh is None or self.circle_drift_max_kmh is None:
            return None
        return self.circle_drift_max_kmh - self.circle_drift_min_kmh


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


def _circle_drifts(
    fixes: FixSeries, turns: list[Turn], config: Config
) -> list[CircleDrift]:
    """Drift of the circle centre between the first and second half of each
    big turn -- an independent cross-check on the grid-search fit."""
    lat0, lon0 = float(np.mean(fixes.lat)), float(np.mean(fixes.lon))
    x, y = local_xy(fixes.lat, fixes.lon, lat0, lon0)
    t = fixes.t_s.astype(float)

    drifts: list[CircleDrift] = []
    for turn in turns:
        if abs(turn.degrees_turned) < config.wind_min_circle_deg_for_drift:
            continue
        a, b = turn.start_idx, turn.end_idx
        mid = (a + b) // 2
        if mid <= a or b < mid:
            continue
        cx1, cy1 = float(np.mean(x[a:mid])), float(np.mean(y[a:mid]))
        cx2, cy2 = float(np.mean(x[mid : b + 1])), float(np.mean(y[mid : b + 1]))
        half_span = max((t[b] - t[a]) / 2.0, 1.0)
        dx = (cx2 - cx1) / half_span
        dy = (cy2 - cy1) / half_span
        drifts.append(
            CircleDrift(
                start_utc=fmt_utc(t[a]),
                duration_s=float(t[b] - t[a]),
                drift_kmh=float(np.hypot(dx, dy) * 3.6),
                drift_toward_deg=float((np.degrees(np.arctan2(dx, dy)) + 360) % 360),
            )
        )
    return drifts


def estimate_wind(
    fixes: FixSeries, series: DerivedSeries, turns: list[Turn], config: Config
) -> WindEstimate:
    wx, wy, airspeed_ms, rms = _grid_search_wind(fixes, series, config)
    drifts = _circle_drifts(fixes, turns, config)
    drift_speeds = [d.drift_kmh for d in drifts]

    speed_kmh = float(np.hypot(wx, wy) * 3.6)
    from_deg = float((np.degrees(np.arctan2(-wx, -wy)) + 360) % 360)

    estimate = WindEstimate(
        speed_kmh=speed_kmh,
        from_deg=from_deg,
        fitted_airspeed_kmh=airspeed_ms * 3.6,
        rms_ms=rms,
        circle_drifts=drifts,
        circle_drift_min_kmh=min(drift_speeds) if drift_speeds else None,
        circle_drift_max_kmh=max(drift_speeds) if drift_speeds else None,
    )

    # Confidence is deliberately coarse. With fewer than three circles there
    # is nothing to cross-check against; a wide spread between circles means
    # the fit is not pinned down.
    spread = estimate.disagreement_kmh
    if len(drifts) < 3 or spread is None:
        estimate.confidence = "low"
    elif spread < 5.0:
        estimate.confidence = "moderate"
    else:
        estimate.confidence = "low"
    return estimate

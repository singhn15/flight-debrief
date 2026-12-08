"""Derived time series: ground speed, vario, heading and turn rate.

Signal-quality decisions here follow the Spec side of the two prototypes:

- Ground speed comes from GPS positions, not the logger's GSP extension
  field, whose unit was never confirmed (assumed km/h from a plausible
  median).
- Heading comes from the bearing between consecutive fixes, not the HDT
  extension field, whose meaning (compass heading vs course over ground)
  was never confirmed.
- Vario uses two-stage smoothing -- smooth the altitude, difference it, then
  smooth the rate -- because raw 1 Hz barometric altitude differenced
  directly is very noisy.

The fix interval is not reliably 1 s (2-3 s gaps appear in these logs), so
every rate divides by the actual dt between fixes and never by an assumed
cadence.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config
from .geo import bearing, haversine, signed_heading_delta
from .parser import FixSeries


@dataclass
class DerivedSeries:
    """Per-fix derived signals, same index space as the FixSeries they came
    from. Index 0 of the rate series is 0.0 (no previous fix to difference
    against)."""

    dt_s: np.ndarray  # seconds since previous fix (dt_s[0] = 0)
    step_dist_m: np.ndarray  # ground distance from previous fix
    speed_ms: np.ndarray  # GPS ground speed
    vario_ms: np.ndarray  # smoothed barometric climb rate
    alt_smooth_m: np.ndarray  # stage-1 smoothed pressure altitude
    heading_deg: np.ndarray  # GPS course over ground
    turn_rate_deg_s: np.ndarray  # signed; positive = clockwise/right

    def __len__(self) -> int:
        return len(self.dt_s)


def smooth(values: np.ndarray, window: int) -> np.ndarray:
    """Centered moving average over +/- `window` samples, shrinking the
    window at the array edges.

    Ports the prototypes' smooth() (docs/igc_analyze_1.py lines 58-63) but
    computed with a cumulative sum instead of a Python loop. Edge handling
    matches: each output is the mean of whatever samples exist in range, so
    the first and last few entries average fewer samples rather than being
    padded or dropped.
    """
    values = np.asarray(values, dtype=float)
    n = len(values)
    if n == 0 or window <= 0:
        return values.copy()

    cumsum = np.concatenate(([0.0], np.cumsum(values)))
    idx = np.arange(n)
    lo = np.maximum(0, idx - window)
    hi = np.minimum(n, idx + window + 1)
    return (cumsum[hi] - cumsum[lo]) / (hi - lo)


def _safe_dt(t_s: np.ndarray) -> np.ndarray:
    """Seconds between consecutive fixes, with dt[0] = 0 and any
    non-positive gap clamped to 1 s to keep rate divisions finite."""
    dt = np.diff(t_s).astype(float)
    dt = np.where(dt <= 0, 1.0, dt)
    return np.concatenate(([0.0], dt))


def compute_series(fixes: FixSeries, config: Config) -> DerivedSeries:
    """Build all derived series for a fix series."""
    n = len(fixes)
    dt = _safe_dt(fixes.t_s)

    # --- ground distance and speed, from GPS positions ---
    step_dist = np.zeros(n)
    if n > 1:
        step_dist[1:] = haversine(
            fixes.lat[:-1], fixes.lon[:-1], fixes.lat[1:], fixes.lon[1:]
        )
    speed = np.zeros(n)
    if n > 1:
        speed[1:] = step_dist[1:] / dt[1:]

    # --- vario: two-stage smoothing of pressure altitude ---
    alt_smooth = smooth(fixes.pressure_alt_m, config.vario_smoothing_window_1)
    vario_raw = np.zeros(n)
    if n > 1:
        vario_raw[1:] = np.diff(alt_smooth) / dt[1:]
    vario = smooth(vario_raw, config.vario_smoothing_window_2)

    # --- heading: bearing between consecutive fixes ---
    heading = np.zeros(n)
    if n > 1:
        heading[1:] = bearing(
            fixes.lat[:-1], fixes.lon[:-1], fixes.lat[1:], fixes.lon[1:]
        )
        # A stationary fix pair yields an arbitrary bearing; carry the
        # previous heading forward instead so turn rate doesn't spike.
        stalled = step_dist < 0.5
        for i in range(1, n):
            if stalled[i]:
                heading[i] = heading[i - 1]
        heading[0] = heading[1] if n > 1 else 0.0

    # --- turn rate: heading change over a time window, not a fixed sample
    # count, since the fix interval varies. Ports the +/- window approach of
    # docs/igc_analyze.py lines 246-250, expressed in seconds.
    turn_rate = np.zeros(n)
    if n > 2:
        half = config.turn_rate_window_s / 2.0
        t = fixes.t_s.astype(float)
        lo_idx = np.searchsorted(t, t - half, side="left")
        hi_idx = np.minimum(np.searchsorted(t, t + half, side="right") - 1, n - 1)
        span = t[hi_idx] - t[lo_idx]
        delta = signed_heading_delta(heading[lo_idx], heading[hi_idx])
        turn_rate = np.where(span > 0, delta / np.maximum(span, 1e-9), 0.0)

    return DerivedSeries(
        dt_s=dt,
        step_dist_m=step_dist,
        speed_ms=speed,
        vario_ms=vario,
        alt_smooth_m=alt_smooth,
        heading_deg=heading,
        turn_rate_deg_s=turn_rate,
    )


def total_degrees_turned(heading_deg: np.ndarray, start: int, stop: int) -> float:
    """Signed sum of heading changes across [start, stop] inclusive.

    This is the 'how far around did the pilot actually go' figure the turn
    detector gates on, as distinct from instantaneous turn rate.
    """
    if stop <= start:
        return 0.0
    window = heading_deg[start : stop + 1]
    return float(np.sum(signed_heading_delta(window[:-1], window[1:])))

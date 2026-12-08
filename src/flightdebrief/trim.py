"""Launch and landing detection.

Gaggle logs while the pilot is still standing on launch and keeps logging
after landing, so the raw first and last fixes are ground time. The Brief's
own prototype used a bare ground-speed threshold on the logger's GSP field
and flagged the weakness itself: it "fires on walking, driving or a GPS
speed spike".

This module uses the Spec side's approach instead -- smoothed GPS-derived
speed plus a sustain check -- ported from docs/igc_analyze_1.py lines 86-109
and parameterized through Config.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config
from .series import DerivedSeries, smooth


@dataclass
class Trim:
    """Airborne window as indices into the full fix series, inclusive."""

    launch_idx: int
    landing_idx: int
    fell_back: bool  # True if detection failed and the whole file was used


def detect_trim(series: DerivedSeries, config: Config) -> Trim:
    """Find the airborne slice [launch_idx, landing_idx].

    Launch is the first fix whose smoothed speed exceeds the launch
    threshold *and* which keeps moving over the following sustain window --
    the guard against a few steps taken on launch, or a single GPS spike.
    Landing is the last fix whose smoothed speed exceeds the (lower) landing
    threshold.
    """
    n = len(series)
    speed = smooth(series.speed_ms, config.gps_speed_smoothing_window)
    t = np.cumsum(series.dt_s)

    launch_idx: int | None = None
    for i in range(1, n):
        if speed[i] <= config.launch_speed_threshold_ms:
            continue
        # Confirm the motion is sustained rather than a one-sample spike.
        window_end = np.searchsorted(
            t, t[i] + config.launch_sustain_window_s, side="right"
        )
        window = speed[i:window_end]
        if len(window) == 0:
            continue
        moving_fraction = float(
            np.mean(window > config.launch_sustain_speed_ms)
        )
        if moving_fraction > config.launch_sustain_fraction:
            launch_idx = i
            break

    if launch_idx is None:
        return Trim(launch_idx=1, landing_idx=n - 1, fell_back=True)

    landing_idx = n - 1
    for i in range(n - 1, launch_idx, -1):
        if speed[i] > config.landing_speed_threshold_ms:
            landing_idx = i
            break

    # Guard against a degenerate window (a file that is nearly all ground
    # time, or detection that collapsed): fall back to the whole file and
    # say so, rather than reporting metrics over five fixes.
    if landing_idx - launch_idx < 5:
        return Trim(launch_idx=1, landing_idx=n - 1, fell_back=True)

    return Trim(launch_idx=launch_idx, landing_idx=landing_idx, fell_back=False)

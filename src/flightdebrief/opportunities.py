"""Lift opportunities: the lift that was worked, and the lift that got away.

Both sides of the same question. A vario reading tells you how fast the wing
is descending, which is the wing's own sink plus whatever the surrounding
air is doing. Subtract the flight's measured neutral-glide sink and what
remains is an estimate of the air's vertical motion:

    air-relative lift ~= vario - baseline_sink

Where that is positive during *straight* flight, the pilot passed through
rising air without circling in it -- a missed opportunity. Where it is
positive during *circling* and the altitude actually went up, the lift was
converted into climb -- worked.

Ports docs/missed_thermals.py (lines 105-150) onto the Phase 1 series and
the measured baseline from metrics.py, and adds the worked side, which the
prototype computed but reported only as a bare count.

Both are estimates, not measurements. See the caveats in the module
docstring of metrics.py and the warnings in analysis.py: a brief brush of
lift may have been an unworkable bubble, and turning itself costs sink, so
a miss is not automatically a mistake. The signal worth acting on is
repetition -- several hits on the same patch.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import Config
from .geo import haversine
from .metrics import fmt_utc
from .parser import FixSeries
from .series import DerivedSeries, total_degrees_turned


@dataclass
class LiftOpportunity:
    """One encounter with rising air, worked or missed.

    Positions are carried so the web UI can mark the encounter on a map and
    on the barograph without re-deriving anything.
    """

    kind: str  # 'worked' or 'missed'
    start_utc: str
    start_idx: int
    end_idx: int
    duration_s: float
    alt_m: float  # altitude at the start of the encounter
    alt_change_m: float  # height actually gained or lost during it
    avg_vario_ms: float
    peak_vario_ms: float
    airmass_lift_ms: float  # average lift relative to neutral glide
    peak_airmass_lift_ms: float
    degrees_turned: float
    dist_from_launch_m: float
    lat: float
    lon: float
    score: float  # airmass lift x duration, for ranking

    @property
    def flew_straight_through(self) -> bool:
        return abs(self.degrees_turned) < 90.0


@dataclass
class OpportunitySummary:
    """The headline numbers. Real fields rather than properties so they
    land in the JSON payload the web app and trend store read."""

    n_worked: int
    n_missed: int
    height_gained_worked_m: float
    height_missed_estimate_m: float
    # Of all the rising air this flight touched, the share that became
    # climb. The single number this module exists to produce.
    conversion_rate: float
    biggest_missed_score: float
    n_repeat_patches: int


@dataclass
class Opportunities:
    summary: OpportunitySummary
    baseline_sink_ms: float
    worked: list[LiftOpportunity] = field(default_factory=list)
    missed: list[LiftOpportunity] = field(default_factory=list)
    # Groups of missed encounters in the same place -- the signal that a
    # patch was repeatedly available and repeatedly passed up.
    repeat_patches: list[list[LiftOpportunity]] = field(default_factory=list)


def _summarize(
    worked: list[LiftOpportunity], missed: list[LiftOpportunity], n_patches: int
) -> OpportunitySummary:
    total = len(worked) + len(missed)
    return OpportunitySummary(
        n_worked=len(worked),
        n_missed=len(missed),
        height_gained_worked_m=float(sum(o.alt_change_m for o in worked)),
        # What the missed lift might have been worth: the air's rising rate
        # times how long the pilot was in it. An upper bound, not a promise
        # -- it assumes the lift would have sustained a full climb.
        height_missed_estimate_m=float(
            sum(o.airmass_lift_ms * o.duration_s for o in missed)
        ),
        conversion_rate=len(worked) / total if total else float("nan"),
        biggest_missed_score=max((o.score for o in missed), default=0.0),
        n_repeat_patches=n_patches,
    )


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    if not np.any(mask):
        return []
    padded = np.concatenate(([False], mask, [False]))
    edges = np.diff(padded.astype(np.int8))
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1) - 1
    return list(zip(starts.tolist(), ends.tolist()))


def _build(
    kind: str,
    a: int,
    b: int,
    fixes: FixSeries,
    series: DerivedSeries,
    baseline: float,
    dist_from_launch: np.ndarray,
) -> LiftOpportunity:
    t = fixes.t_s.astype(float)
    window = series.vario_ms[a : b + 1]
    avg = float(np.mean(window))
    peak = float(np.max(window))
    duration = float(t[b] - t[a])
    return LiftOpportunity(
        kind=kind,
        start_utc=fmt_utc(t[a]),
        start_idx=a,
        end_idx=b,
        duration_s=duration,
        alt_m=float(series.alt_smooth_m[a]),
        alt_change_m=float(series.alt_smooth_m[b] - series.alt_smooth_m[a]),
        avg_vario_ms=avg,
        peak_vario_ms=peak,
        airmass_lift_ms=avg - baseline,
        peak_airmass_lift_ms=peak - baseline,
        degrees_turned=total_degrees_turned(series.heading_deg, a, b),
        dist_from_launch_m=float(dist_from_launch[a]),
        lat=float(fixes.lat[a]),
        lon=float(fixes.lon[a]),
        score=(avg - baseline) * duration,
    )


def find_opportunities(
    fixes: FixSeries,
    series: DerivedSeries,
    config: Config,
    baseline_sink_ms: float,
) -> Opportunities:
    """Find every encounter with rising air, split into worked and missed.

    `baseline_sink_ms` is the flight's measured neutral-glide sink from
    metrics.baseline_sink(). It is passed in rather than recomputed so the
    whole report rests on one baseline.
    """
    empty = Opportunities(
        summary=_summarize([], [], 0), baseline_sink_ms=baseline_sink_ms
    )
    if np.isnan(baseline_sink_ms) or len(fixes) < 3:
        return empty

    t = fixes.t_s.astype(float)
    dist_from_launch = haversine(fixes.lat[0], fixes.lon[0], fixes.lat, fixes.lon)
    air_lift = series.vario_ms - baseline_sink_ms

    # The circling test uses the same threshold as turn-event detection, so
    # "straight" here means the same thing it means everywhere else in the
    # report.
    circling = np.abs(series.turn_rate_deg_s) >= config.turn_rate_threshold_deg_s

    margin = config.missed_lift_margin_ms
    min_duration = config.missed_lift_min_duration_s

    # --- missed: straight flight through air rising above the margin ---
    missed_mask = (~circling) & (air_lift > margin)
    missed: list[LiftOpportunity] = []
    for a, b in _runs(missed_mask):
        if t[b] - t[a] < min_duration:
            continue
        missed.append(
            _build("missed", a, b, fixes, series, baseline_sink_ms, dist_from_launch)
        )

    # --- worked: circling that actually gained height ---
    worked_mask = circling & (air_lift > margin)
    worked: list[LiftOpportunity] = []
    for a, b in _runs(worked_mask):
        if t[b] - t[a] < min_duration:
            continue
        gained = series.alt_smooth_m[b] - series.alt_smooth_m[a]
        if gained < config.worked_lift_min_gain_m:
            continue
        worked.append(
            _build("worked", a, b, fixes, series, baseline_sink_ms, dist_from_launch)
        )

    missed.sort(key=lambda o: -o.score)
    worked.sort(key=lambda o: -o.alt_change_m)
    patches = cluster_repeat_encounters(missed, config.repeat_encounter_radius_m)
    return Opportunities(
        summary=_summarize(worked, missed, len(patches)),
        baseline_sink_ms=baseline_sink_ms,
        worked=worked,
        missed=missed,
        repeat_patches=patches,
    )


def cluster_repeat_encounters(
    opportunities: list[LiftOpportunity], radius_m: float = 300.0
) -> list[list[LiftOpportunity]]:
    """Group encounters that happened in roughly the same place.

    The interpretation rule from the original spec: a single brush of lift
    may have been an unworkable bubble, but three hits on the same patch is
    a real signal. Returns groups of two or more, largest first.
    """
    remaining = list(opportunities)
    clusters: list[list[LiftOpportunity]] = []
    while remaining:
        seed = remaining.pop(0)
        group = [seed]
        still_remaining = []
        for other in remaining:
            if haversine(seed.lat, seed.lon, other.lat, other.lon) <= radius_m:
                group.append(other)
            else:
                still_remaining.append(other)
        remaining = still_remaining
        if len(group) > 1:
            clusters.append(group)
    clusters.sort(key=lambda g: -len(g))
    return clusters

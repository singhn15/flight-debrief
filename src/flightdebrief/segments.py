"""Event detection: lift segments, turns, and thermal/glide segmentation.

The event *definitions* here come from the Brief side of the two prototypes
(docs/igc_analyze.py lines 262-296, docs/igc_detail.py lines 428-462) --
lift above +0.3 m/s sustained 8 s, turns at 4 deg/s totalling 150 deg -- but
they are evaluated against the improved vario and bearing-derived turn-rate
series from series.py rather than each prototype's own inline computation.

Thermal/glide segmentation and achieved glide ratio come from the Spec side
(docs/igc_analyze_1.py lines 346-392). They answer the project's core
question directly -- how much of the lift found actually became climb -- and
reuse the same up/down classification, so they belong alongside the rest.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config
from .metrics import fmt_utc
from .parser import FixSeries
from .series import DerivedSeries, total_degrees_turned


@dataclass
class LiftSegment:
    """A stretch of rising air. net_heading_change_deg is the tell: a small
    value means the pilot flew straight through the lift instead of
    turning in it."""

    start_utc: str
    start_idx: int
    end_idx: int
    duration_s: float
    gain_m: float
    peak_vario_ms: float
    avg_speed_kmh: float
    net_heading_change_deg: float


@dataclass
class Turn:
    start_utc: str
    start_idx: int
    end_idx: int
    duration_s: float
    degrees_turned: float
    alt_change_m: float
    avg_vario_ms: float
    mean_turn_rate_deg_s: float
    direction: str  # 'left' or 'right'


@dataclass
class Thermal:
    start_utc: str
    duration_s: float
    gain_m: float
    avg_climb_ms: float
    peak_climb_ms: float


@dataclass
class GlideStats:
    glide_time_s: float
    glide_distance_m: float
    glide_height_lost_m: float
    achieved_glide_ratio: float | None


@dataclass
class TurnSummary:
    n_turns: int
    n_big_circles: int
    n_gained: int
    n_lost: int
    total_gain_m: float
    total_loss_m: float
    mean_rate_gained_deg_s: float
    mean_rate_lost_deg_s: float
    share_of_turns_gaining: float  # the progress marker across flights


@dataclass
class Segments:
    lift: list[LiftSegment]
    turns: list[Turn]
    turn_summary: TurnSummary
    thermals: list[Thermal]
    glide: GlideStats
    climb_time_s: float
    best_thermal: Thermal | None


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """Contiguous True runs in a boolean mask, as inclusive (start, end)
    index pairs."""
    if not np.any(mask):
        return []
    padded = np.concatenate(([False], mask, [False]))
    edges = np.diff(padded.astype(np.int8))
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1) - 1
    return list(zip(starts.tolist(), ends.tolist()))


def find_lift_segments(
    fixes: FixSeries, series: DerivedSeries, config: Config
) -> list[LiftSegment]:
    """Runs of vario above the lift threshold, lasting at least the minimum
    duration."""
    t = fixes.t_s.astype(float)
    pa = fixes.pressure_alt_m
    mask = series.vario_ms > config.lift_segment_vario_threshold_ms

    segments: list[LiftSegment] = []
    for a, b in _runs(mask):
        duration = float(t[b] - t[a])
        if duration < config.lift_segment_min_duration_s:
            continue
        segments.append(
            LiftSegment(
                start_utc=fmt_utc(t[a]),
                start_idx=a,
                end_idx=b,
                duration_s=duration,
                gain_m=float(pa[b] - pa[a]),
                peak_vario_ms=float(np.max(series.vario_ms[a : b + 1])),
                avg_speed_kmh=float(np.mean(series.speed_ms[a : b + 1]) * 3.6),
                net_heading_change_deg=total_degrees_turned(series.heading_deg, a, b),
            )
        )
    return segments


def find_turns(fixes: FixSeries, series: DerivedSeries, config: Config) -> list[Turn]:
    """Continuous same-direction turning above the rate threshold, gated on
    total degrees turned so a brief wobble doesn't count as a circle."""
    t = fixes.t_s.astype(float)
    pa = fixes.pressure_alt_m
    rate = series.turn_rate_deg_s
    threshold = config.turn_rate_threshold_deg_s

    turns: list[Turn] = []
    for sign, label in ((1, "right"), (-1, "left")):
        for a, b in _runs(rate * sign >= threshold):
            degrees = total_degrees_turned(series.heading_deg, a, b)
            if abs(degrees) < config.turn_min_total_deg:
                continue
            duration = max(float(t[b] - t[a]), 1.0)
            turns.append(
                Turn(
                    start_utc=fmt_utc(t[a]),
                    start_idx=a,
                    end_idx=b,
                    duration_s=float(t[b] - t[a]),
                    degrees_turned=degrees,
                    alt_change_m=float(pa[b] - pa[a]),
                    avg_vario_ms=float((pa[b] - pa[a]) / duration),
                    mean_turn_rate_deg_s=abs(degrees) / duration,
                    direction=label,
                )
            )
    turns.sort(key=lambda turn: turn.start_idx)
    return turns


def summarize_turns(turns: list[Turn], config: Config) -> TurnSummary:
    """Split turns into those that gained height and those that lost it.

    Ports docs/igc_detail.py lines 443-462. Note the prototype's own flagged
    weakness is preserved here: a turn that exactly broke even counts as
    lost, and entry/exit drift is included in the altitude delta.
    """
    gained = [turn for turn in turns if turn.alt_change_m > 0]
    lost = [turn for turn in turns if turn.alt_change_m <= 0]

    def mean_rate(group: list[Turn]) -> float:
        return (
            float(np.mean([turn.mean_turn_rate_deg_s for turn in group]))
            if group
            else float("nan")
        )

    return TurnSummary(
        n_turns=len(turns),
        n_big_circles=sum(
            1 for turn in turns if abs(turn.degrees_turned) >= config.turn_big_circle_deg
        ),
        n_gained=len(gained),
        n_lost=len(lost),
        total_gain_m=float(sum(turn.alt_change_m for turn in gained)),
        total_loss_m=float(sum(turn.alt_change_m for turn in lost)),
        mean_rate_gained_deg_s=mean_rate(gained),
        mean_rate_lost_deg_s=mean_rate(lost),
        share_of_turns_gaining=(len(gained) / len(turns)) if turns else float("nan"),
    )


def segment_thermals_and_glides(
    fixes: FixSeries, series: DerivedSeries, config: Config
) -> tuple[list[Thermal], GlideStats, float]:
    """Classify every sample as climbing, sinking or flat, then group runs.

    A thermal is a climbing run clearing both the minimum gain and minimum
    duration gates -- deliberately conservative so bumps aren't counted.
    The achieved glide ratio is total glide distance over total glide height
    lost: real glide through real air, so it reads below the wing's polar.
    """
    t = fixes.t_s.astype(float)
    alt = series.alt_smooth_m
    vario = series.vario_ms
    band = config.thermal_vario_band_ms

    thermals: list[Thermal] = []
    climb_time = 0.0
    glide_time = 0.0
    glide_dist = 0.0
    glide_drop = 0.0

    for a, b in _runs(vario > band):
        duration = float(t[b] - t[a])
        gain = float(alt[b] - alt[a])
        climb_time += duration
        if gain > config.thermal_min_gain_m and duration > config.thermal_min_duration_s:
            thermals.append(
                Thermal(
                    start_utc=fmt_utc(t[a]),
                    duration_s=duration,
                    gain_m=gain,
                    avg_climb_ms=gain / duration if duration else 0.0,
                    peak_climb_ms=float(np.max(vario[a : b + 1])),
                )
            )

    for a, b in _runs(vario < -band):
        glide_time += float(t[b] - t[a])
        glide_dist += float(np.sum(series.step_dist_m[a + 1 : b + 1]))
        glide_drop += max(0.0, float(alt[a] - alt[b]))

    ratio = glide_dist / glide_drop if glide_drop > 5 else None
    return (
        thermals,
        GlideStats(
            glide_time_s=glide_time,
            glide_distance_m=glide_dist,
            glide_height_lost_m=glide_drop,
            achieved_glide_ratio=ratio,
        ),
        climb_time,
    )


def compute_segments(
    fixes: FixSeries, series: DerivedSeries, config: Config
) -> Segments:
    lift = find_lift_segments(fixes, series, config)
    turns = find_turns(fixes, series, config)
    thermals, glide, climb_time = segment_thermals_and_glides(fixes, series, config)
    return Segments(
        lift=lift,
        turns=turns,
        turn_summary=summarize_turns(turns, config),
        thermals=thermals,
        glide=glide,
        climb_time_s=climb_time,
        best_thermal=max(thermals, key=lambda th: th.gain_m) if thermals else None,
    )

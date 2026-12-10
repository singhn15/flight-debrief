"""Tunable thresholds for flight analysis.

Every default here traces to a specific line in one of the two prototype
scripts that this package replaces (docs/igc_analyze.py, docs/igc_detail.py,
docs/igc_analyze_1.py, docs/missed_thermals.py) -- see the project plan for
the full reconciliation table. Keeping them in one dataclass instead of
scattered magic numbers is what lets a future change be reviewed against its
origin instead of silently drifting.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from pathlib import Path
import tomllib


@dataclass(frozen=True)
class Config:
    # --- launch / landing detection (trim.py) ---
    launch_speed_threshold_ms: float = 2.0
    landing_speed_threshold_ms: float = 1.5
    launch_sustain_window_s: float = 15.0
    launch_sustain_fraction: float = 0.6
    launch_sustain_speed_ms: float = 1.0
    gps_speed_smoothing_window: int = 3

    # --- derived series smoothing (series.py) ---
    vario_smoothing_window_1: int = 3
    vario_smoothing_window_2: int = 2
    turn_rate_window_s: float = 6.0
    ground_speed_max_percentile: float = 0.98

    # --- turn / lift event detection (segments.py) ---
    # Unifies the Brief's own flagged 3 deg/s vs 4 deg/s inconsistency into
    # one value, used both for turn-event detection and the straight-vs-
    # turning split.
    turn_rate_threshold_deg_s: float = 4.0
    turn_min_total_deg: float = 150.0
    turn_big_circle_deg: float = 300.0
    lift_segment_vario_threshold_ms: float = 0.3
    lift_segment_min_duration_s: float = 8.0

    # --- thermal / glide segmentation (segments.py) ---
    thermal_vario_band_ms: float = 0.25
    thermal_min_gain_m: float = 15.0
    thermal_min_duration_s: float = 20.0

    # --- baseline glide sink (metrics.py) ---
    # Deliberately a DIFFERENT threshold than turn_rate_threshold_deg_s
    # above: this one is a loose "definitely not turning" gate used only to
    # pick samples for the empirical baseline-sink median. Kept separate on
    # purpose -- see the plan's reconciliation table.
    baseline_straight_turn_rate_deg_s: float = 8.0

    # --- lift opportunities (opportunities.py) ---
    # How much better than neutral glide the air has to be before an
    # encounter counts, and how long it has to last. From the Spec side
    # (docs/missed_thermals.py LIFT_MARGIN / MIN_DUR).
    missed_lift_margin_ms: float = 0.6
    missed_lift_min_duration_s: float = 6.0
    # A circling encounter must actually gain this much to count as worked.
    worked_lift_min_gain_m: float = 8.0
    # Encounters within this distance of each other are the same patch of
    # air -- repeated hits on one patch are the signal worth acting on.
    repeat_encounter_radius_m: float = 300.0

    # --- wind estimate (wind.py) ---
    wind_grid_search_range_ms: float = 8.0
    wind_grid_search_step_ms: float = 0.1
    wind_min_circle_deg_for_drift: float = 300.0

    # --- terrain (terrain.py) ---
    # Both ends of a flight are excluded from the minimum-height-above-
    # ground figure. Near the landing every flight touches zero, and just
    # after launch the height is zero by construction -- that is the point
    # the whole terrain calibration is anchored to. Without both cuts the
    # metric reads about zero for every flight and carries no information.
    #
    # The cut is by time at the start and by distance at the end, on
    # purpose: a ridge-soaring flight spends its time close to the slope
    # near launch, and that low clearance is real and worth reporting, so
    # excluding a radius around launch would throw away the signal.
    near_landing_radius_m: float = 300.0
    min_agl_exclude_after_launch_s: float = 30.0
    # The minimum is taken over a rolling median rather than raw samples.
    # A 30 m elevation grid occasionally puts a single cell tens of metres
    # off -- a gorge averaged against its walls, a cliff edge between two
    # posts -- and a strict minimum would report that artefact as the
    # closest the pilot came to the ground. A genuine low pass lasts many
    # seconds and survives the filter; a one-cell spike does not.
    min_agl_median_window_s: float = 9.0

    # --- lift map height bands (heatmap.py) ---
    # Samples closer than this to the ground are left out of the lift map
    # entirely. 30 m is one SRTM post: below that the elevation model's own
    # vertical error is the same size as the height being measured, so the
    # AGL figure stops meaning anything. It also happens to be where the
    # air stops meaning anything -- the first seconds of the ground run,
    # the flare at landing, and the rotor off the takeoff lip. Measured on
    # this logbook the sub-zero samples (impossible by definition: 0.7% of
    # airborne time) average -1.9 m/s, and within 600 m of launch the
    # 0-30 m slice reads +0.12 m/s against +0.33 for 30-50 m. Keeping them
    # drags every square around takeoff toward sink that the pilot never
    # had the option of using.
    lift_map_min_agl_m: float = 30.0
    # The two height-band boundaries. Picked from where the time actually
    # is rather than on round numbers: across these 28 flights they split
    # airborne time 29/43/24%, which keeps all three bands populated
    # enough to clear the several-flights confidence bar. See heatmap.py
    # for why equal-width bands do not work here.
    lift_map_low_band_top_m: float = 100.0
    lift_map_mid_band_top_m: float = 200.0

    # --- misc ---
    near_launch_radius_m: float = 600.0
    per_minute_table: bool = True
    local_utc_offset_hours: float = 5.75  # Nepal, UTC+5:45

    @classmethod
    def from_toml(cls, path: str | Path) -> "Config":
        """Load overrides from a TOML file; fields not present keep their
        dataclass default."""
        data = tomllib.loads(Path(path).read_text())
        valid = {f.name for f in fields(cls)}
        unknown = set(data) - valid
        if unknown:
            raise ValueError(f"Unknown config field(s): {sorted(unknown)}")
        return cls(**data)

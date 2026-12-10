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

    # --- calm-air polar (polar.py) ---
    # The wing's all-up takeoff weight: pilot, wing, harness, reserve,
    # clothing and everything carried. DECLARED BY THE PILOT, not measured
    # from anything in the log -- no IGC field carries it. It is here rather
    # than hardcoded because sink scales as sqrt(wing loading), so every
    # polar figure is meaningless without the weight it was flown at, and
    # because the only way to use a measured point at a different load is to
    # know the load it came from.
    all_up_weight_kg: float = 100.0
    # Wing area, if the pilot supplies it. Normally unknown: the IGC header
    # records "Ozone/Geo 6" with no size, and the Geo 6 ships in several
    # sizes with different areas. Left None rather than guessed -- it is
    # only needed to express loading in kg/m2, and the re-weighting formula
    # does not need it at all because the area cancels out of a ratio of two
    # loadings for the same wing.
    wing_area_m2: float | None = None
    # Calm-air gates. The vario IQR is the headline discriminator because
    # convection is lumpy whatever its mean: across the 28 flights here the
    # thermic days run 0.91-1.57 m/s and the four calm ones 0.43-0.74, so
    # 0.80 sits in the gap rather than being fitted to either side.
    polar_calm_max_vario_iqr_ms: float = 0.80
    # Lift averaged over this long could have been a climb rather than a
    # bump, so nothing anywhere in the flight may exceed the threshold over
    # this window. The threshold itself is deliberately the same
    # lift_segment_vario_threshold_ms the rest of the package uses -- this is
    # the same question ("is that lift?"), so a second number for it would
    # be a second place for the answer to drift.
    polar_calm_lift_window_s: float = 30.0
    polar_calm_max_sustained_lift_ms: float = 0.30
    # Height won back as a share of height lost. The crudest gate and the
    # one closest to what the pilot felt; a genuinely calm sledder reads
    # about 1%.
    polar_calm_max_height_regain_pct: float = 5.0
    # A turn must cover a whole circle before its ground-velocity scatter
    # constrains the wind in both axes. Partial arcs fit a circle just as
    # neatly while leaving the centre free to slide along the arc, which is
    # a confident-looking answer that is wrong in one direction.
    polar_circle_min_deg: float = 360.0
    # Glide-segment gates. The altitude residual is the steadiness test: 1 m
    # altitude quantisation alone contributes about 0.3 m RMS and the
    # observed floor on calm segments is 0.55-0.67 m, so 1.5 m is roughly
    # 2.5x the noise floor -- above that, the air is moving on the segment's
    # own timescale and the fitted slope is not a steady-state sink.
    polar_glide_min_duration_s: float = 20.0
    polar_glide_max_alt_residual_m: float = 1.5
    polar_glide_max_speed_sd_kmh: float = 6.0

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

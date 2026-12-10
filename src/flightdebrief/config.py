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

    # --- evidence-linked flags (flags.py) ---
    # These are the only thresholds here that were not inherited from a
    # prototype: flags are new, so every number below was chosen by
    # measuring firing rates across the 28 real logs in raw-igc/ and the
    # measured rate is recorded beside it. A flag that fires on every flight
    # is a label rather than an observation, so the rate IS the acceptance
    # test for the threshold.
    #
    # "Left the launch area" window. Three minutes is not a free parameter
    # chosen to make the rate look good: it is the window
    # metrics.alt_above_launch_at_3min_m already reports, and inventing a
    # different one here would leave two figures on the same page describing
    # different things. Fires on 17 of 28 flights (61%) -- high, and that is
    # the honest answer for this site rather than a tuning failure. Most
    # flights from Sarangkot do commit to the glide across the valley
    # early; the 39% that do not are the days the launch thermal worked.
    flag_left_launch_within_s: float = 180.0
    # ...and had not climbed above launch by more than this before going.
    # On this logbook the condition is redundant -- every flight that left
    # inside three minutes had also never been more than 21 m up -- so it
    # costs nothing in firing rate. It is kept because it is what makes the
    # claim defensible: the flag is about committing to a glide before
    # working the launch area, not about leaving, and a pilot who climbs
    # out and then heads off must not see it. One deck of height above
    # launch, roughly, so a single surge off the ramp does not clear it.
    flag_left_launch_min_gain_m: float = 25.0
    # "Started a turn in sink": how far back from the turn's start to look,
    # matching config.turn_rate_window_s so the air the pilot was reacting
    # to covers the same span the turn-rate detector smooths over.
    flag_turn_entry_window_s: float = 6.0
    # How much worse than neutral glide that approach has to be. Deliberately
    # the same magnitude as lift_segment_vario_threshold_ms: the band inside
    # +/- 0.3 m/s is the flight's own noise floor, and a turn entered there
    # was entered on nothing readable, not on sink.
    flag_turn_entry_sink_ms: float = 0.3
    # Both gates have to clear. The count stops one search turn reading as a
    # habit -- the claim this rule makes is repetition. The share stops a
    # long flight being flagged for being long: a raw count rises with turn
    # count regardless of how well the flight was flown, the same trap
    # store.py's TREND_METRICS comment records for n_missed. One turn in
    # five is a bar a pilot can hold in their head.
    #
    # The share distribution across these 28 flights has no natural gap
    # (0.00 to 0.30, densely filled), so 0.20 is a judgement rather than a
    # discovered boundary. 5 of 28 flights (18%) clear both gates, which is
    # the check that the judgement is informative. The 96-minute flight
    # sits at 0.19, just under -- that is the bar doing its work, not a
    # miss.
    flag_turns_in_sink_min_count: int = 3
    flag_turns_in_sink_min_share: float = 0.20
    # "Flew through strong lift." missed_lift_margin_ms (0.6 m/s over 6 s)
    # is the right gate for counting every encounter the flight touched,
    # which is what the conversion rate needs; it is far too low to make a
    # claim about, clearing on 26 of 28 flights. 1.5 m/s is 2.5x that, and
    # 10 s is long enough that the air was a feature rather than a bump:
    # 6 of 28 flights (21%). At 1.2 m/s it would be 12 of 28, which reads
    # as a running commentary rather than a finding.
    flag_strong_lift_ms: float = 1.5
    flag_strong_lift_min_duration_s: float = 10.0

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

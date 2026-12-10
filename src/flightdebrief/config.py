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

    # --- per-circle wind fit (wind.py) ---
    # The fit solves centre + radius + drift + rotation rate against one
    # circle's fixes, so unlike centroid differencing it needs only ONE
    # circle. Every gate below exists because a least-squares fit always
    # returns something: these are the cases where what it returns is not
    # the wind.
    #
    # Seven free parameters and two rows per fix, so 12 fixes leaves 17
    # degrees of freedom. The real circles here run 13-36 fixes (median 24)
    # at a 1 s cadence, so this rejects none of them -- it is a guard for
    # sparser logs, where a 3 s cadence would put a 22 s circle at 8 fixes.
    wind_fit_min_fixes: int = 12
    # How much of a full turn the fitted rotation has to cover. THE gate
    # that matters. A partial arc is not merely imprecise, it is biased:
    # with a synthetic circle whose radius breathes +-20% through the turn
    # (a pilot centring a thermal), recovery of a true 4.0 m/s wind reads
    # -2.4 m/s low over half a turn, -0.84 over 288 deg, -0.43 over 324 deg
    # and -0.08 over a complete 360. A non-constant turn rate biases the
    # other way, up to +0.69. The arc aliases the circle's own geometry
    # onto the drift term, which is the same family of error as the
    # semicircle-centroid bug this module was written to kill.
    #
    # 330 holds that residual bias under about 0.5 m/s, below the ~1 m/s
    # circle-to-circle scatter measured on real flights, so it is not the
    # limiting error. It is measured from the FITTED rotation rate times
    # the span, not from summed GPS bearings: the split into circles counts
    # cumulative |heading change|, which an S-turn inflates, so a span can
    # bank up 360 deg of wobble while rotating only 213 deg net.
    wind_fit_min_sweep_deg: float = 330.0
    # Radius bounds. Below ~10 m the circle is smaller than the GPS error's
    # own correlation length and radius trades off against noise; above
    # ~150 m the sinusoid is so flat over one span that it is nearly
    # degenerate with the straight drift term, which is the ill-conditioned
    # case the covariance would have to be trusted to catch. Real thermal
    # circles here are 27-53 m (p5-p95, max 72), so neither bound fires on
    # this logbook -- they are there for the slow course change that the
    # turn detector happens to call a circle.
    wind_fit_min_radius_m: float = 10.0
    wind_fit_max_radius_m: float = 150.0
    # RMS distance from the fitted drifting circle. Real circles sit at
    # 1.3-3.8 m (p5-p95, max 5.1), which is GPS noise plus a little
    # thermalling slop. Ten metres is more than a quarter of the median
    # radius: past that the track was not a translated circle at all -- a
    # figure-of-eight or a reversal -- and the parameters are meaningless
    # however small their formal errors come out.
    wind_fit_max_residual_m: float = 10.0
    # Floor on the same residual when it feeds the covariance. A consumer
    # GPS does not fix position better than about a metre, so a fit whose
    # residual comes out below that has not measured a cleaner circle -- it
    # has been handed smoothed or synthetic positions. Without the floor
    # such a fit reports zero uncertainty and maximum confidence, which is
    # exactly the failure this module exists to avoid: on a noiseless
    # synthetic circle in nil wind the drift comes back as 1e-9 m/s with a
    # 1e-9 standard error, and a signal-to-noise test on those two numbers
    # is reading floating-point rounding. Real circles here sit at 2.2 m
    # median, so the floor never binds on real data.
    wind_fit_min_residual_m: float = 1.0
    # The rotation rate is found by a 1-D search bracketed as a multiple of
    # 2*pi/span, the rate implied by the span being one circle. The fitted
    # ratio lands at 0.63-1.15 (p1-p99) on real circles, so this bracket
    # is loose enough; a solution pinned to either end is reported as a
    # failed fit rather than used.
    wind_fit_omega_bracket_lo: float = 0.55
    wind_fit_omega_bracket_hi: float = 1.70
    # Multiplier on the covariance's standard error. The textbook
    # sigma^2 (J'J)^-1 assumes independent errors, and position errors are
    # anything but: GPS error is strongly autocorrelated and the pilot's
    # radius wanders, so consecutive fixes repeat each other's error and
    # the sample count overstates the information.
    #
    # Measured three ways. Synthetic AR(1) position noise (rho 0.8) needs
    # 2.8x; a synthetic +-20% breathing radius needs 2.5x. On real
    # flights, two circles inside ONE turn run see the same wind, so their
    # disagreement is error: 101 such pairs differ by a median 1.15 m/s
    # while the raw covariance claims 0.21, implying 4.3x (5.1x once the
    # sweep gate above is applied). The real figure is the larger because
    # it also contains genuine air motion -- a thermal core wanders
    # relative to the mean wind -- which is part of the uncertainty on
    # "the wind" anyway. 4.5 takes the conservative end.
    #
    # Checked NOT to be the bad circles: gating on residual RMS, on
    # radius, on fix count and on swept angle each leaves the ratio at
    # 4.3-5.1, and the disagreement does not grow with the height climbed
    # between the two circles, so it is not shear either.
    #
    # Re-measure this if the recorder changes, by the real-data route: fit
    # every circle, take the pairs that sit inside one turn run, and
    # compare their disagreement against the combined stderr the fit
    # claims. tests/golden/test_wind_methods.py does exactly that and will
    # fail if this number drifts out of range.
    wind_fit_stderr_inflation: float = 4.5
    # Confidence from signal-to-noise on the drift vector: speed over its
    # own standard error. The direction's standard error is 1/snr radians,
    # so snr 4 pins the direction to about +-14 deg and snr 2 to about
    # +-29 deg. Below 2 the vector is not resolved -- which is the correct
    # answer in nil wind, where the speed is well known to be near zero
    # and the direction does not exist.
    wind_fit_good_snr: float = 4.0
    wind_fit_moderate_snr: float = 2.0
    # 'good' also wants more than one circle, so that the circles can be
    # checked against each other rather than trusted one at a time.
    wind_fit_good_min_circles: int = 3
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

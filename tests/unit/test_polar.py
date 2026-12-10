"""Calm-air polar extraction.

Built around synthetic flights whose answer is known before the code runs,
because on a real flight there is nothing to check a polar against -- which
is the entire reason the module reports what it could not establish. A
synthetic glide at a chosen airspeed, sinking at a chosen rate, in a chosen
wind, has one right answer and the fit either returns it or does not.

Two tests here are deliberately about things the detector *cannot* do:
`test_a_uniformly_sinking_airmass_still_reads_as_calm` and
`test_no_slope_when_the_wind_could_have_invented_the_speed_spread`. A test
suite that only demonstrates the happy path would be confirming the author's
beliefs rather than checking them, and both of these limits are load-bearing
-- the first is why the pooled result carries an airmass systematic at all,
the second is why a single glide yields one point instead of a curve.
"""
from __future__ import annotations

import numpy as np
import pytest

from flightdebrief.config import Config
from flightdebrief.parser import Fix, FixSeries
from flightdebrief.polar import (
    assess_airmass,
    compute_polar,
    density_ratio,
    find_glide_segments,
    sea_level_factor,
    sink_at_weight,
    wind_from_turn_circles,
)
from flightdebrief.segments import compute_segments
from flightdebrief.series import compute_series

LAT0, LON0 = 28.0, 83.0
M_PER_DEG_LAT = 110574.0
M_PER_DEG_LON = 111320.0 * np.cos(np.radians(LAT0))


class Builder:
    """Accumulates fixes from flown legs, in metres and seconds.

    Works in a local flat frame and converts at the end, which keeps each leg
    readable as "fly this heading at this speed for this long" instead of as
    latitude arithmetic.
    """

    def __init__(self, alt_m: float = 1600.0) -> None:
        self.x = 0.0
        self.y = 0.0
        self.alt = alt_m
        self.t = 0
        self.fixes: list[Fix] = []
        self._emit()

    def _emit(self) -> None:
        self.fixes.append(
            Fix(
                t_s=self.t,
                lat=LAT0 + self.y / M_PER_DEG_LAT,
                lon=LON0 + self.x / M_PER_DEG_LON,
                pressure_alt_m=self.alt,
                gnss_alt_m=self.alt,
                valid="A",
            )
        )

    def _step(self, vx: float, vy: float, climb: float) -> None:
        self.t += 1
        self.x += vx
        self.y += vy
        self.alt += climb
        self._emit()

    def straight(
        self,
        seconds: int,
        airspeed_ms: float,
        heading_deg: float,
        climb_ms: float,
        wind_ms: float = 0.0,
        wind_from_deg: float = 0.0,
    ) -> "Builder":
        heading = np.radians(heading_deg)
        toward = np.radians((wind_from_deg + 180.0) % 360.0)
        wx, wy = wind_ms * np.sin(toward), wind_ms * np.cos(toward)
        for _ in range(seconds):
            self._step(
                airspeed_ms * np.sin(heading) + wx,
                airspeed_ms * np.cos(heading) + wy,
                climb_ms,
            )
        return self

    def circle(
        self,
        turns: float,
        airspeed_ms: float,
        period_s: int,
        climb_ms: float,
        wind_ms: float = 0.0,
        wind_from_deg: float = 0.0,
    ) -> "Builder":
        toward = np.radians((wind_from_deg + 180.0) % 360.0)
        wx, wy = wind_ms * np.sin(toward), wind_ms * np.cos(toward)
        for step in range(int(turns * period_s)):
            heading = 2 * np.pi * step / period_s
            self._step(
                airspeed_ms * np.sin(heading) + wx,
                airspeed_ms * np.cos(heading) + wy,
                climb_ms,
            )
        return self

    def series(self) -> FixSeries:
        return FixSeries.from_fixes(self.fixes)


def analyse(builder: Builder, config: Config):
    """The three objects `compute_polar` needs, from a built flight."""
    fixes = builder.series()
    series = compute_series(fixes, config)
    return fixes, series, compute_segments(fixes, series, config)


# --- the physics helpers ---------------------------------------------------


def test_sink_scales_as_the_square_root_of_weight():
    """The one formula that lets a measured point move to another load. A 4x
    weight is a 2x sink, which is the whole content of the sqrt law."""
    assert sink_at_weight(-1.0, 100.0, 400.0) == pytest.approx(-2.0)
    assert sink_at_weight(-1.3, 100.0, 100.0) == pytest.approx(-1.3)
    # Heavier always sinks faster, lighter always slower -- a sign slip here
    # would silently invert every re-weighted figure.
    assert sink_at_weight(-1.3, 100.0, 115.0) < -1.3
    assert sink_at_weight(-1.3, 100.0, 85.0) > -1.3


def test_reweighting_round_trips():
    """100 -> 115 -> 100 has to come back, or the two directions disagree."""
    there = sink_at_weight(-1.305, 100.0, 115.0)
    assert sink_at_weight(there, 115.0, 100.0) == pytest.approx(-1.305)


def test_sea_level_reduction_leaves_the_glide_ratio_alone():
    """Speed and sink both carry sqrt(1/rho), so their ratio must not move.
    If this ever fails, one of the two axes is being corrected twice."""
    factor = sea_level_factor(1285.0)
    assert factor > 1.0  # thinner air up there, so TAS exceeds the equivalent
    speed, sink = 34.88, -1.305
    assert (speed / factor) / abs(sink / factor) == pytest.approx(speed / abs(sink))
    assert density_ratio(0.0) == pytest.approx(1.0)
    assert density_ratio(1285.0) == pytest.approx(0.882, abs=0.005)


# --- the wind and airspeed fit ---------------------------------------------


@pytest.mark.parametrize(
    "wind_from,wind_ms", [(0.0, 3.0), (90.0, 2.0), (210.0, 4.0), (300.0, 1.5)]
)
def test_a_full_circle_recovers_both_the_wind_and_the_airspeed(wind_from, wind_ms):
    """The way out of the airspeed problem. Ground velocity through a whole
    turn traces a circle centred on the wind with the airspeed as its radius,
    so one complete 360 pins down both at once."""
    config = Config()
    builder = Builder().circle(
        2.0, 9.5, 24, -1.2, wind_ms=wind_ms, wind_from_deg=wind_from
    )
    fixes, series, segments = analyse(builder, config)
    wind = wind_from_turn_circles(fixes, series, segments, config)

    assert wind is not None
    assert wind.speed_kmh == pytest.approx(wind_ms * 3.6, abs=0.4)
    assert abs((wind.from_deg - wind_from + 180) % 360 - 180) < 6
    assert wind.turn_airspeed_kmh == pytest.approx(9.5 * 3.6, abs=0.6)
    # A full circle samples every heading, which is what makes the centre
    # well determined in both axes.
    assert wind.conditioning < 12


def test_a_partial_turn_is_not_used():
    """Half a turn fits a circle neatly while leaving the centre free to
    slide along the arc -- a confident answer that is wrong in one direction.
    The gate is on degrees covered, so this must return nothing at all."""
    config = Config()
    builder = Builder().circle(0.55, 9.5, 24, -1.2, wind_ms=3.0, wind_from_deg=90.0)
    fixes, series, segments = analyse(builder, config)
    assert wind_from_turn_circles(fixes, series, segments, config) is None


def test_airspeed_is_recovered_on_a_glide_flown_across_a_wind():
    """The end-to-end claim: fly a known airspeed in a known wind and the
    glide segments report the airspeed, not the ground speed. Without the
    wind correction the two differ by over 3 km/h here."""
    config = Config()
    builder = Builder()
    builder.circle(2.0, 9.6, 24, -1.3, wind_ms=2.5, wind_from_deg=120.0)
    # Headings far enough apart that the turn between legs registers as a
    # turn: a 20-degree step spread over the 6 s turn-rate window is only
    # 3.3 deg/s and would leave the legs glued into one run.
    for heading in (150.0, 240.0, 330.0):
        builder.straight(
            40, 9.6, heading, -1.3, wind_ms=2.5, wind_from_deg=120.0
        )
    fixes, series, segments = analyse(builder, config)
    wind = wind_from_turn_circles(fixes, series, segments, config)
    found = find_glide_segments(fixes, series, segments, config, wind)

    assert len(found) >= 3
    for segment in found:
        assert segment.airspeed_kmh == pytest.approx(9.6 * 3.6, abs=0.8)
        assert segment.sink_ms == pytest.approx(-1.3, abs=0.05)


def test_without_a_full_circle_the_sink_survives_but_the_airspeed_does_not():
    """A straight-only glide still measures sink exactly -- sink does not
    care about wind -- but the airspeed is genuinely unknowable, and must
    come back as None rather than as the ground speed wearing a disguise."""
    config = Config()
    builder = Builder().straight(
        120, 9.6, 200.0, -1.25, wind_ms=3.0, wind_from_deg=90.0
    )
    fixes, series, segments = analyse(builder, config)
    result = compute_polar(fixes, series, segments, config)

    assert result.calm.is_calm
    assert result.wind is None
    assert result.point is not None
    assert result.point.sink_ms == pytest.approx(-1.25, abs=0.02)
    assert result.point.airspeed_kmh is None
    assert result.point.glide_ratio is None
    assert any("half a polar point" in note for note in result.notes)


# --- the calm test ---------------------------------------------------------


def test_a_thermic_flight_is_rejected():
    """The check that matters most. Climbs in the trace must disqualify the
    whole flight, because the straight glides between them look perfectly
    well-formed and would be measuring the air."""
    config = Config()
    builder = Builder(alt_m=1200.0)
    for _ in range(4):
        builder.straight(45, 9.6, 200.0, -1.3)
        builder.circle(3.0, 9.0, 22, +2.2)
    fixes, series, segments = analyse(builder, config)
    result = compute_polar(fixes, series, segments, config)

    assert not result.calm.is_calm
    assert result.calm.reasons
    # Nothing is extracted from a flight that failed the gate, not even the
    # straight segments that would have passed on their own.
    assert result.segments == []
    assert result.point is None


def test_a_uniformly_sinking_airmass_still_reads_as_calm():
    """A documented blind spot, asserted so it stays documented.

    Uniform vertical air motion adds a constant to every sample: the vario
    spread is unchanged, nothing climbs, no thermal appears. So a glide
    through a quietly subsiding airmass passes every calm gate and reports a
    sink rate 0.4 m/s worse than the wing's own. No statistic computed from
    one flight can catch this, which is exactly why the pooled result carries
    a cross-flight systematic instead of pretending the single-flight error
    bar is the whole story.
    """
    config = Config()
    wing_sink, airmass = -1.0, -0.4
    builder = Builder().straight(150, 9.6, 200.0, wing_sink + airmass)
    fixes, series, segments = analyse(builder, config)
    result = compute_polar(fixes, series, segments, config)

    assert result.calm.is_calm, "a uniform downdraught is invisible to the gates"
    assert result.point is not None
    assert result.point.sink_ms == pytest.approx(wing_sink + airmass, abs=0.02)
    assert result.point.sink_ms < wing_sink  # the wing is flattered or maligned


def test_one_strong_climb_is_enough_to_disqualify_a_quiet_day():
    """A flight can be smooth for twenty minutes and still have been on a
    thermic day. The best-lift gate looks at the best air anywhere in the
    flight, not at the average, so declining the climb does not make the day
    calm."""
    config = Config()
    builder = Builder(alt_m=1400.0)
    builder.straight(200, 9.6, 200.0, -1.2)
    builder.straight(40, 9.6, 200.0, +1.5)  # flown straight through lift
    builder.straight(200, 9.6, 200.0, -1.2)
    fixes, series, segments = analyse(builder, config)
    calm = assess_airmass(fixes, series, segments, config)

    assert not calm.is_calm
    assert calm.best_sustained_lift_ms > config.polar_calm_max_sustained_lift_ms
    assert any("real lift in the air" in reason for reason in calm.reasons)


# --- segment gating -------------------------------------------------------


def test_turning_seconds_never_become_polar_points():
    """A banked wing is loaded by roughly 1/cos(bank): it flies faster and
    sinks faster, so it is not on the straight-flight polar. The turns are
    for the wind fit only, and these two uses must not leak into each other.
    """
    config = Config()
    builder = Builder()
    # The circle sinks harder than the straight legs, as a real banked turn
    # does. If any of it reached the polar the point would be dragged toward
    # -1.7 instead of sitting at -1.2. The gap is kept to 0.5 m/s so the
    # flight still passes the calm gate -- a turn sinking 1.2 m/s worse than
    # the glide would widen the vario spread enough to be rejected as
    # convection, which is correct behaviour but tests something else.
    builder.circle(2.0, 10.5, 20, -1.7)
    builder.straight(45, 9.6, 200.0, -1.2)
    builder.circle(2.0, 10.5, 20, -1.7)
    builder.straight(45, 9.6, 290.0, -1.2)
    fixes, series, segments = analyse(builder, config)
    result = compute_polar(fixes, series, segments, config)

    assert result.point is not None
    assert result.point.sink_ms == pytest.approx(-1.2, abs=0.08)
    turning = np.abs(series.turn_rate_deg_s) >= config.turn_rate_threshold_deg_s
    for segment in result.segments:
        window = slice(segment.start_idx, segment.end_idx + 1)
        assert not turning[window].any(), "a turning sample reached the polar"


def test_a_lumpy_descent_is_not_a_steady_glide():
    """The sink of a segment is only a polar point if the descent was
    steady. Oscillating the air makes the altitude trace depart from its own
    straight-line fit, and that residual is the gate."""
    config = Config()
    builder = Builder()
    for step in range(120):
        builder.straight(1, 9.6, 200.0, -1.2 + 2.5 * np.sin(step / 3.0))
    fixes, series, segments = analyse(builder, config)
    found = find_glide_segments(fixes, series, segments, config, None)
    assert found == []


# --- what the result refuses to say ---------------------------------------


def test_no_slope_when_the_wind_could_have_invented_the_speed_spread():
    """A single glide at one trim setting is one point.

    Flown on several headings in a wind, the airspeeds come out looking
    spread even though the pilot never changed speed: swinging the heading
    moves the along-track wind component by up to 2|w|. So the apparent
    spread has to beat 2|w| before it means anything, and here it does not.
    """
    config = Config()
    builder = Builder()
    builder.circle(2.0, 9.6, 24, -1.3, wind_ms=3.0, wind_from_deg=120.0)
    for heading in (160.0, 200.0, 240.0, 280.0):
        builder.straight(35, 9.6, heading, -1.3, wind_ms=3.0, wind_from_deg=120.0)
    fixes, series, segments = analyse(builder, config)
    result = compute_polar(fixes, series, segments, config)

    assert result.point is not None
    assert result.slope is None
    assert result.slope_refused_because is not None
    assert "one point at one trim setting" in result.slope_refused_because


def test_a_real_speed_sweep_in_still_air_does_produce_a_slope():
    """The other side of the same gate: when the pilot really did change
    speed and the air really was still, the slope is reported. Without this
    the refusal above would be indistinguishable from a module that can
    never fit anything."""
    config = Config()
    builder = Builder()
    builder.circle(2.0, 9.6, 24, -1.3)
    # A plausible polar shape: faster costs sink. 0.035 m/s per km/h, which
    # is inside the plausible band the module checks against. Each leg is
    # flown on a different heading purely so the runs separate instead of
    # merging into one 175 s stretch whose altitude trace would then curve
    # away from a straight line and be rejected as unsteady. The air is
    # still, so the heading cannot affect the recovered airspeed.
    for airspeed, heading in (
        (8.5, 20.0),
        (9.6, 110.0),
        (11.0, 200.0),
        (12.5, 290.0),
        (14.0, 20.0),
    ):
        sink = -1.0 - 0.035 * (airspeed * 3.6 - 30.0)
        builder.straight(35, airspeed, heading, sink)
    fixes, series, segments = analyse(builder, config)
    result = compute_polar(fixes, series, segments, config)

    assert result.slope is not None, result.slope_refused_because
    assert result.slope.d_sink_per_kmh == pytest.approx(-0.035, abs=0.012)
    assert result.slope.speed_spread_kmh > 15


def test_the_declared_weight_travels_with_every_figure():
    """A sink rate without the weight it was flown at is meaningless, so the
    weight is on the point itself rather than somewhere alongside it."""
    config = Config(all_up_weight_kg=112.0)
    builder = Builder().straight(120, 9.6, 200.0, -1.25)
    fixes, series, segments = analyse(builder, config)
    result = compute_polar(fixes, series, segments, config)

    assert result.at_weight_kg == 112.0
    assert result.point is not None
    assert result.point.at_weight_kg == 112.0
    # No area declared, so loading in kg/m2 is unavailable rather than
    # invented -- the IGC header records no wing size.
    assert result.wing_loading_kg_m2 is None


def test_wing_loading_appears_only_once_an_area_is_supplied():
    config = Config(all_up_weight_kg=100.0, wing_area_m2=25.0)
    builder = Builder().straight(120, 9.6, 200.0, -1.25)
    fixes, series, segments = analyse(builder, config)
    result = compute_polar(fixes, series, segments, config)
    assert result.wing_loading_kg_m2 == pytest.approx(4.0)

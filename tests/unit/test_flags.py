"""Evidence-linked flags.

Built on synthetic flights with a known structure, so each rule is checked
against a situation whose answer is known rather than against a real log
where "that looks about right" is the only available verdict.

Two groups of tests matter more than the rest and are worth naming:

- the **negative** cases. Each rule has a gate whose whole job is to not
  fire, and a gate that never gets exercised is a gate that can quietly
  stop working. The gain condition on the launch rule is redundant on the
  pilot's own 28 logs -- every flight that left early had also never
  climbed -- so these synthetic tests are the *only* place it is tested at
  all.
- the **evidence** cases. A flag without a correct index range is worse
  than no flag, because it sends the reader to the wrong second and looks
  authoritative doing it. So the cited indices are checked against the
  track, not just checked for existence.
"""
from __future__ import annotations

import numpy as np
import pytest

from flightdebrief.config import Config
from flightdebrief.flags import Flag, compute_flags
from flightdebrief.geo import haversine
from flightdebrief.metrics import compute_metrics
from flightdebrief.opportunities import find_opportunities
from flightdebrief.parser import Fix, FixSeries
from flightdebrief.segments import compute_segments
from flightdebrief.series import compute_series

# ~9.8 m of easting per second at this latitude, close enough to a real
# glide speed that turn detection and the lift-duration gates behave the
# way they do on a real log.
STEP_LON = 0.0001
LAT0, LON0 = 28.0, 83.0
CIRCLE_RADIUS_DEG = 0.0005  # ~55 m, a plausible thermalling circle
CIRCLE_PERIOD_S = 24  # 15 deg/s, well clear of the 4 deg/s turn threshold


def _series(fixes: list[Fix]) -> FixSeries:
    return FixSeries.from_fixes(fixes)


def flags_for(fixes: FixSeries, config: Config | None = None) -> list[Flag]:
    """Run the pipeline stages the rules compose, then the rules.

    Deliberately the same call order analysis.py uses: the rules read the
    measured baseline, the detected turns and the classified encounters, so
    a test that fed them anything else would be testing a different thing
    from what ships.
    """
    config = config or Config()
    series = compute_series(fixes, config)
    metrics = compute_metrics(fixes, series, config)
    segments = compute_segments(fixes, series, config)
    opportunities = find_opportunities(
        fixes, series, config, metrics.baseline_sink_ms
    )
    return compute_flags(fixes, series, config, metrics, segments, opportunities)


def by_rule(flags: list[Flag], rule: str) -> Flag | None:
    return next((flag for flag in flags if flag.rule == rule), None)


# --- track builders ----------------------------------------------------


def glide_away(duration_s: int = 400, vario: float = -1.0, alt: float = 1500.0):
    """Fly dead straight away from launch, sinking steadily.

    Heading east, ~9.8 m/s, so the 600 m launch radius is crossed around
    the 61st second -- well inside three minutes.
    """
    fixes = []
    for i in range(duration_s):
        fixes.append(
            Fix(
                t_s=i,
                lat=LAT0,
                lon=LON0 + STEP_LON * i,
                pressure_alt_m=alt + vario * i,
                gnss_alt_m=alt + vario * i,
                valid="A",
            )
        )
    return _series(fixes)


def climb_then_glide_away(
    climb_s: int = 70, climb_ms: float = 2.0, glide_s: int = 330
):
    """Climb above launch while still close to it, then glide away.

    The departure still happens inside three minutes, so this flight clears
    the launch rule's *timing* condition and must be stopped by its height
    condition alone. That is the only thing this builder exists to test.

    The climb is flown as circles so the track stays near launch while the
    height comes on; flying straight up-and-out would move the pilot out of
    the radius during the climb and test nothing.
    """
    fixes: list[Fix] = []
    alt = 1500.0
    t = 0
    for i in range(climb_s):
        angle = 2 * np.pi * i / CIRCLE_PERIOD_S
        alt += climb_ms
        fixes.append(
            Fix(
                t_s=t,
                lat=LAT0 + CIRCLE_RADIUS_DEG * np.cos(angle),
                lon=LON0 + CIRCLE_RADIUS_DEG * np.sin(angle),
                pressure_alt_m=alt,
                gnss_alt_m=alt,
                valid="A",
            )
        )
        t += 1
    lon = LON0
    for _ in range(glide_s):
        lon += STEP_LON
        alt -= 1.0
        fixes.append(
            Fix(t_s=t, lat=LAT0, lon=lon, pressure_alt_m=alt, gnss_alt_m=alt, valid="A")
        )
        t += 1
    return _series(fixes)


def ridge_beat(duration_s: int = 900, vario: float = -0.1):
    """Stay inside the launch radius the whole flight, beating back and
    forth over a 400 m line."""
    fixes = []
    alt = 1500.0
    for i in range(duration_s):
        # A 160 s there-and-back, peaking about 390 m out.
        leg = i % 160
        offset = leg if leg < 80 else 160 - leg
        alt += vario
        fixes.append(
            Fix(
                t_s=i,
                lat=LAT0,
                lon=LON0 + STEP_LON * offset * 0.5,
                pressure_alt_m=alt,
                gnss_alt_m=alt,
                valid="A",
            )
        )
    return _series(fixes)


def circles_with_approaches(
    specs: list[tuple[float, float]],
    *,
    cruise_vario: float = -1.0,
    approach_s: int = 12,
    straight_s: int = 45,
    lead_s: int = 90,
):
    """A chain of full circles, each with its own approach and circle vario.

    `specs` is one (approach_vario, circle_vario) pair per circle. The
    geometry is what makes this usable: every circle is entered at its
    northernmost point travelling due east and left at the same point on
    the same heading, so circles chain onto straight easterly legs with no
    heading kink at the joins. A kink registers as turning, which would
    either inflate a turn's measured degrees or merge two circles into one
    turn -- and then the test would be measuring the builder rather than
    the rule.

    The launch point is placed far enough west that the whole chain sits
    outside the 600 m launch radius from the first circle onward, so the
    launch rule stays out of the way of the turn rule.
    """
    fixes: list[Fix] = []
    alt = 3000.0
    t = 0
    entry_lat = LAT0 + CIRCLE_RADIUS_DEG
    lon = LON0 - STEP_LON * lead_s

    def straight(seconds: int, approach_vario: float | None) -> None:
        nonlocal alt, t, lon
        for i in range(seconds):
            # The approach is the tail of the straight leg: the air the
            # pilot was reading when they decided to turn.
            in_approach = approach_vario is not None and i >= seconds - approach_s
            alt += approach_vario if in_approach else cruise_vario
            lon += STEP_LON
            fixes.append(
                Fix(t_s=t, lat=entry_lat, lon=lon,
                    pressure_alt_m=alt, gnss_alt_m=alt, valid="A")
            )
            t += 1

    for index, (approach_vario, circle_vario) in enumerate(specs):
        straight(lead_s if index == 0 else straight_s, approach_vario)
        centre_lon = lon
        for i in range(CIRCLE_PERIOD_S):
            angle = 2 * np.pi * i / CIRCLE_PERIOD_S
            alt += circle_vario
            fixes.append(
                Fix(
                    t_s=t,
                    lat=LAT0 + CIRCLE_RADIUS_DEG * np.cos(angle),
                    lon=centre_lon + CIRCLE_RADIUS_DEG * np.sin(angle),
                    pressure_alt_m=alt,
                    gnss_alt_m=alt,
                    valid="A",
                )
            )
            t += 1
        lon = centre_lon

    straight(straight_s, None)
    return _series(fixes)


def straight_through_lift(air_ms: float, lift_s: int, baseline: float = -1.0):
    """Fly straight through one patch of rising air, never turning.

    Vario inside the patch is the wing's sink plus the air, which is the
    only thing a vario can report -- the detector's job is to subtract the
    measured baseline back out.
    """
    fixes = []
    alt = 1500.0
    profile = [0.0] * 120 + [air_ms] * lift_s + [0.0] * 120
    for i, air in enumerate(profile):
        alt += baseline + air
        fixes.append(
            Fix(
                t_s=i,
                lat=LAT0,
                lon=LON0 + STEP_LON * i,
                pressure_alt_m=alt,
                gnss_alt_m=alt,
                valid="A",
            )
        )
    return _series(fixes)


# --- the invariant that makes the feature shippable --------------------


@pytest.mark.parametrize(
    "fixes",
    [
        glide_away(),
        climb_then_glide_away(),
        ridge_beat(),
        circles_with_approaches([(-2.5, -2.0)] * 4),
        straight_through_lift(2.0, 20),
    ],
    ids=["glide-away", "climb-then-glide", "ridge-beat", "sink-circles", "strong-lift"],
)
def test_every_flag_cites_at_least_one_span_inside_the_series(fixes):
    """The feature's one hard constraint: no flag without evidence, and no
    evidence pointing outside the flight it describes.

    A flag whose indices are out of range would still render -- the UI
    clamps -- and would send the reader confidently to the wrong second.
    """
    flags = flags_for(fixes)
    n = len(fixes)
    for flag in flags:
        assert flag.evidence, f"{flag.rule} fired with no evidence"
        assert flag.headline and flag.detail
        for span in flag.evidence:
            assert 0 <= span.start_idx <= span.end_idx < n
            assert span.duration_s >= 0
            assert span.label


def test_rule_order_is_stable():
    """Flags come out in rule order, not firing order, so the golden
    snapshots and the UI don't reshuffle when one number moves."""
    fixes = glide_away()
    first = [flag.rule for flag in flags_for(fixes)]
    second = [flag.rule for flag in flags_for(fixes)]
    assert first == second


# --- left the launch area early ----------------------------------------


def test_leaving_the_launch_area_early_fires():
    flag = by_rule(flags_for(glide_away()), "left_launch_early")
    assert flag is not None
    assert "launch area" in flag.headline


def test_the_cited_span_really_is_the_crossing():
    """The evidence has to end on the sample that crossed the radius, with
    the one before it still inside. Checked against the track rather than
    against the rule's own arithmetic."""
    fixes = glide_away()
    config = Config()
    flag = by_rule(flags_for(fixes, config), "left_launch_early")
    assert flag is not None
    span = flag.evidence[0]
    dist = haversine(fixes.lat[0], fixes.lon[0], fixes.lat, fixes.lon)

    assert span.start_idx == 0, "the evidence should start at takeoff"
    assert dist[span.end_idx] > config.near_launch_radius_m
    assert dist[span.end_idx - 1] <= config.near_launch_radius_m
    assert span.duration_s <= config.flag_left_launch_within_s


def test_staying_near_launch_does_not_fire():
    """A ridge beat never leaves the radius, so there is nothing to claim."""
    assert by_rule(flags_for(ridge_beat()), "left_launch_early") is None


def test_climbing_out_before_leaving_does_not_fire():
    """The condition that carries the claim.

    This flight leaves inside three minutes, so the timing gate passes. It
    must still not fire, because the pilot climbed first -- the flag is
    about committing to a glide before working the launch area, not about
    leaving. On the pilot's own logs the two always coincide, so this is
    the only test that separates them.
    """
    fixes = climb_then_glide_away()
    config = Config()
    dist = haversine(fixes.lat[0], fixes.lon[0], fixes.lat, fixes.lon)
    elapsed = fixes.t_s.astype(float) - fixes.t_s[0]
    crossing = int(np.flatnonzero(dist > config.near_launch_radius_m)[0])
    assert elapsed[crossing] <= config.flag_left_launch_within_s, (
        "builder no longer leaves inside the window, so this tests nothing"
    )
    gain = float(np.max(fixes.pressure_alt_m[: crossing + 1]) - fixes.pressure_alt_m[0])
    assert gain > config.flag_left_launch_min_gain_m

    assert by_rule(flags_for(fixes, config), "left_launch_early") is None


def test_a_late_departure_does_not_fire():
    """Leaving after the window is just a flight, however it ended."""
    config = Config()
    late = Config(flag_left_launch_within_s=30.0)
    fixes = glide_away()
    assert by_rule(flags_for(fixes, config), "left_launch_early") is not None
    assert by_rule(flags_for(fixes, late), "left_launch_early") is None


# --- started turning in sink -------------------------------------------


def test_repeatedly_turning_in_sink_fires_and_cites_every_entry():
    fixes = circles_with_approaches([(-2.5, -2.0)] * 4)
    config = Config()
    series = compute_series(fixes, config)
    segments = compute_segments(fixes, series, config)
    assert len(segments.turns) == 4, (
        f"builder produced {len(segments.turns)} turns, not 4 -- the circles "
        "merged or split, so the rule is not being tested"
    )

    flag = by_rule(flags_for(fixes, config), "turns_started_in_sink")
    assert flag is not None
    assert len(flag.evidence) == 4
    # Worst entry first: a pilot wants the clearest example, and the
    # ordering is part of the contract the detail text promises.
    assert flag.detail.endswith("worst first.")
    # Each cited span has to cover its turn and really have lost height.
    alt = fixes.pressure_alt_m
    for span in flag.evidence:
        assert alt[span.end_idx] < alt[span.start_idx]


def test_turning_in_lift_does_not_fire():
    """Same geometry, same number of turns, air going up instead of down."""
    fixes = circles_with_approaches([(0.5, 1.0)] * 4)
    assert by_rule(flags_for(fixes), "turns_started_in_sink") is None


def test_turning_in_sink_but_gaining_height_does_not_fire():
    """Entered on nothing but the climb came good anyway.

    The rule claims wasted height, so a turn that gained cannot be part of
    the evidence however bad its entry looked.
    """
    fixes = circles_with_approaches([(-2.5, 1.5)] * 4)
    assert by_rule(flags_for(fixes), "turns_started_in_sink") is None


def test_one_search_turn_is_not_a_pattern():
    """The count gate. Turning to find out whether anything is there is how
    the sport works; the rule only claims repetition."""
    fixes = circles_with_approaches([(-2.5, -2.0)] + [(0.5, 1.0)] * 3)
    config = Config()
    flags = flags_for(fixes, config)
    assert by_rule(flags, "turns_started_in_sink") is None
    # ...and lowering only the count gate brings it back, which proves the
    # count is what stopped it rather than something incidental.
    relaxed = Config(flag_turns_in_sink_min_count=1)
    assert by_rule(flags_for(fixes, relaxed), "turns_started_in_sink") is not None


def test_a_long_flight_is_not_flagged_for_being_long():
    """The share gate, and the reason it exists.

    Three sink entries out of twenty turns is 15% -- under the bar. Without
    a share gate the same three entries would fire on the longer flight and
    not on a short one that did it every time, which is backwards. This is
    the trap store.py's TREND_METRICS comment records for `n_missed`.
    """
    specs = [(-2.5, -2.0)] * 3 + [(0.5, 1.0)] * 17
    fixes = circles_with_approaches(specs)
    config = Config()
    series = compute_series(fixes, config)
    turns = compute_segments(fixes, series, config).turns
    assert len(turns) == 20, f"builder produced {len(turns)} turns, not 20"

    assert by_rule(flags_for(fixes, config), "turns_started_in_sink") is None
    # The count gate alone is satisfied (3 >= 3), so the share is what
    # stopped it. Relaxing only the share proves that.
    relaxed = Config(flag_turns_in_sink_min_share=0.1)
    flag = by_rule(flags_for(fixes, relaxed), "turns_started_in_sink")
    assert flag is not None
    assert len(flag.evidence) == 3


def test_a_flight_with_no_turns_does_not_fire():
    assert by_rule(flags_for(glide_away()), "turns_started_in_sink") is None


# --- flew through strong lift ------------------------------------------


def test_strong_lift_flown_through_fires_and_cites_the_patch():
    fixes = straight_through_lift(air_ms=2.0, lift_s=20)
    config = Config()
    flag = by_rule(flags_for(fixes, config), "strong_lift_flown_through")
    assert flag is not None
    assert len(flag.evidence) == 1

    span = flag.evidence[0]
    assert span.duration_s >= config.flag_strong_lift_min_duration_s
    # The cited span has to sit inside the patch, which the builder puts at
    # samples 120-139. Smoothing lets the detector's edges drift a few
    # samples; it must not land in the still air either side.
    assert 110 <= span.start_idx <= 135
    assert 125 <= span.end_idx <= 150


def test_weak_lift_is_an_encounter_but_not_a_flag():
    """The rule raises the bar rather than restating `missed`.

    0.8 m/s over 20 s clears the opportunity detector's 0.6 m/s margin, so
    it is counted in the conversion rate -- but it is not strong enough to
    make a claim about, which is the whole reason this rule has its own
    threshold.
    """
    fixes = straight_through_lift(air_ms=0.8, lift_s=20)
    config = Config()
    series = compute_series(fixes, config)
    metrics = compute_metrics(fixes, series, config)
    opportunities = find_opportunities(
        fixes, series, config, metrics.baseline_sink_ms
    )
    assert opportunities.summary.n_missed >= 1, (
        "builder no longer produces an encounter at all, so this tests nothing"
    )
    assert by_rule(flags_for(fixes, config), "strong_lift_flown_through") is None


def test_brief_strong_lift_is_not_a_flag():
    """Strong but short: 8 s is under the 10 s bar, which is there because
    a bubble that brief may not have been workable at all."""
    assert by_rule(
        flags_for(straight_through_lift(air_ms=2.0, lift_s=8)),
        "strong_lift_flown_through",
    ) is None


def test_lift_that_was_circled_in_is_not_flown_through():
    """Worked lift is not a missed chance, so the rule must not see it.

    The approach vario has to match the cruise here. The builder's approach
    leg is *straight* flight, so strong lift placed there is genuinely
    something the pilot flew through before turning -- which this rule is
    right to flag and which would make the test pass for the wrong reason.
    The lift belongs in the circle alone.
    """
    fixes = circles_with_approaches([(-1.0, 2.0)] * 3, cruise_vario=-1.0)
    config = Config()
    series = compute_series(fixes, config)
    metrics = compute_metrics(fixes, series, config)
    opportunities = find_opportunities(
        fixes, series, config, metrics.baseline_sink_ms
    )
    assert opportunities.summary.n_worked >= 1, (
        "builder no longer produces worked lift, so this tests nothing"
    )
    assert by_rule(flags_for(fixes, config), "strong_lift_flown_through") is None


# --- degenerate inputs -------------------------------------------------


def test_a_flight_with_no_measurable_baseline_produces_no_flags():
    """Two of the three rules are measured against the flight's own neutral
    sink. With no straight-flight samples there is no baseline, and a rule
    that carried on would be comparing against NaN."""
    fixes = circles_with_approaches([(-2.5, -2.0)] * 2, lead_s=0, straight_s=0)
    config = Config(baseline_straight_turn_rate_deg_s=0.0)
    series = compute_series(fixes, config)
    metrics = compute_metrics(fixes, series, config)
    assert np.isnan(metrics.baseline_sink_ms)
    segments = compute_segments(fixes, series, config)
    opportunities = find_opportunities(
        fixes, series, config, metrics.baseline_sink_ms
    )
    flags = compute_flags(fixes, series, config, metrics, segments, opportunities)
    assert by_rule(flags, "turns_started_in_sink") is None
    assert by_rule(flags, "strong_lift_flown_through") is None

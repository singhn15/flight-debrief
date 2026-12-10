"""Wind estimation.

Every estimator here is checked against a synthetic flight with a known
wind injected, which is the only way to know whether it is right -- on a
real flight there is no truth to compare against, which is exactly why the
module reports its confidence. Cross-method agreement on the real logs is
checked separately, in tests/golden/test_wind_methods.py.

A least-squares fit always returns something, so the per-circle tests below
are written to try to make it return the wrong thing: a partial arc, a
radius so large the circle is nearly straight, a figure-of-eight, a
noiseless track, dead calm air. The ones that pass by being REJECTED
matter as much as the ones that pass by recovering a number.
"""
from __future__ import annotations

import numpy as np
import pytest

from flightdebrief.config import Config
from flightdebrief.parser import Fix, FixSeries
from flightdebrief.segments import find_turns
from flightdebrief.series import compute_series
from flightdebrief.wind import _circular_mean, _fit_one_circle, estimate_wind

M_PER_DEG_LAT = 110574.0
M_PER_DEG_LON = 111320.0 * np.cos(np.radians(28.0))


def flight_in_wind(
    wind_from_deg: float,
    wind_ms: float,
    airspeed_ms: float = 9.5,
    n_circles: int = 6,
    period_s: int = 24,
) -> FixSeries:
    """A pilot circling at constant airspeed while the air moves.

    Ground track = airspeed circle + wind drift, which is what the grid
    search has to undo.
    """
    lat0, lon0 = 28.0, 83.0
    m_per_deg_lon = 111320.0 * np.cos(np.radians(lat0))

    # Wind vector points downwind (where the air is going).
    toward = np.radians((wind_from_deg + 180) % 360)
    wind_x = wind_ms * np.sin(toward)  # east
    wind_y = wind_ms * np.cos(toward)  # north

    x = y = 0.0
    fixes = []
    for t in range(n_circles * period_s):
        heading = 2 * np.pi * t / period_s
        x += (airspeed_ms * np.sin(heading) + wind_x)
        y += (airspeed_ms * np.cos(heading) + wind_y)
        fixes.append(
            Fix(
                t_s=t,
                lat=lat0 + y / M_PER_DEG_LAT,
                lon=lon0 + x / m_per_deg_lon,
                pressure_alt_m=1500.0 + t * 0.5,
                gnss_alt_m=1500.0 + t * 0.5,
                valid="A",
            )
        )
    return FixSeries.from_fixes(fixes)


def drifting_circle(
    wind_from_deg: float,
    wind_ms: float,
    radius_m: float = 40.0,
    period_s: float = 22.0,
    dt_s: float = 1.0,
    turns: float = 1.0,
    noise_m: float = 0.0,
    sense: int = 1,
    seed: int = 0,
    start_phase: float = 0.7,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """One drifting circle in local metres: exactly the fit's own model.

    Returns (t, x, y, turn_sign). Written in metres rather than as a
    FixSeries so `_fit_one_circle` can be driven directly, which is what
    lets the ill-conditioned cases be tested at all -- a partial arc or a
    200 m radius would never survive the turn detector to reach the fit
    through `estimate_wind`.

    `sense` is which way the pilot turns. Wind does not depend on it and
    circle geometry does, so it is the lever the handedness tests pull.
    """
    rng = np.random.default_rng(seed)
    omega = sense * 2 * np.pi / period_s
    t = np.arange(0.0, turns * period_s + 1e-9, dt_s)
    toward = np.radians((wind_from_deg + 180) % 360)
    wind_x, wind_y = wind_ms * np.sin(toward), wind_ms * np.cos(toward)

    phase = start_phase + omega * t
    x = 120.0 + wind_x * t + radius_m * np.sin(phase)
    y = -80.0 + wind_y * t + radius_m * np.cos(phase)
    if noise_m:
        x = x + rng.normal(0.0, noise_m, len(t))
        y = y + rng.normal(0.0, noise_m, len(t))
    return t, x, y, float(np.sign(omega))


def fitted_wind(config: Config, **kwargs) -> tuple[float, float, float]:
    """Drift speed, the bearing it came FROM, and the speed's stderr."""
    t, x, y, sense = drifting_circle(**kwargs)
    result = _fit_one_circle(t, x, y, sense, config)
    assert result is not None, "the fit rejected a circle it should have taken"
    drift, covariance, _ = result
    speed = float(np.hypot(*drift))
    from_deg = float((np.degrees(np.arctan2(-drift[0], -drift[1])) + 360) % 360)
    if speed > 0:
        along = drift / speed
        stderr = float(np.sqrt(along @ covariance @ along))
    else:
        stderr = float(np.sqrt(max(covariance[0, 0], covariance[1, 1])))
    return speed, from_deg, stderr


def glide_then_circle(
    wind_from_deg: float,
    wind_ms: float,
    n_circles: float = 1.4,
    airspeed_ms: float = 9.5,
    period_s: int = 22,
    climb_ms: float = 1.0,
    dt_s: int = 1,
) -> FixSeries:
    """Straight in, circle `n_circles` times, straight out again.

    The shape of a real thermal entry, and the case the whole exercise is
    about: just over one complete circle, so differencing successive
    centres has nothing to difference and only the per-circle fit can say
    anything. Six of the 28 real flights look like this.

    The default is 1.4 circles rather than 1.0 because the turn detector
    trims both ends of a turn run -- turn rate is averaged over a 6 s
    window, so the first and last few seconds of a circle read below the
    threshold once straight flight is averaged in. A pilot who wants one
    detectable full circle has to fly rather more than 360 degrees, which
    is exactly why seven of the ten turns on the 9 November flight yield
    no circle at all.
    """
    lat0, lon0 = 28.0, 83.0
    toward = np.radians((wind_from_deg + 180) % 360)
    wind_x, wind_y = wind_ms * np.sin(toward), wind_ms * np.cos(toward)

    x = y = 0.0
    alt = 1500.0
    fixes = []
    lead_s = 40
    turning_s = round(n_circles * period_s)
    total = lead_s + turning_s + lead_s
    for step in range(0, total, dt_s):
        if step < lead_s or step >= lead_s + turning_s:
            # Straight north, losing height.
            vx, vy = 0.0, airspeed_ms
            alt -= 1.0 * dt_s
        else:
            heading = 2 * np.pi * (step - lead_s) / period_s
            vx = airspeed_ms * np.sin(heading)
            vy = airspeed_ms * np.cos(heading)
            alt += climb_ms * dt_s
        x += (vx + wind_x) * dt_s
        y += (vy + wind_y) * dt_s
        fixes.append(
            Fix(
                t_s=step,
                lat=lat0 + y / M_PER_DEG_LAT,
                lon=lon0 + x / M_PER_DEG_LON,
                pressure_alt_m=alt,
                gnss_alt_m=alt,
                valid="A",
            )
        )
    return FixSeries.from_fixes(fixes)


@pytest.mark.parametrize(
    "from_deg,speed_ms",
    [(0.0, 4.0), (90.0, 3.0), (180.0, 5.0), (270.0, 3.5)],
)
def test_recovers_an_injected_wind(from_deg, speed_ms):
    """The only way to know whether the estimate is right: inject a known
    wind and see if it comes back."""
    config = Config()
    fixes = flight_in_wind(from_deg, speed_ms)
    series = compute_series(fixes, config)
    turns = find_turns(fixes, series, config)
    wind = estimate_wind(fixes, series, turns, config)

    assert wind.source == "circle-fit"
    # The fit's model IS a drifting circle, so on a synthetic drifting
    # circle it is exact rather than approximate. A loose tolerance here
    # would hide a real error, so this is held tight deliberately.
    assert wind.speed_kmh == pytest.approx(speed_ms * 3.6, abs=0.05)
    # Compare bearings modulo 360 so 359 vs 1 isn't a 358-degree error.
    error = abs((wind.from_deg - from_deg + 180) % 360 - 180)
    assert error < 1, f"wind direction off by {error:.1f} deg"

    # Both cross-checks still run and still get reported.
    assert wind.drift_speed_kmh == pytest.approx(speed_ms * 3.6, abs=0.5)
    assert wind.fit_speed_kmh is not None
    assert wind.drift_agreement_deg is not None


def test_measured_circles_are_preferred_over_the_whole_flight_fit():
    """Both circle methods measure the wind directly; the whole-flight fit
    infers it from an assumption (constant airspeed) that pilots violate,
    so it never leads when a circle is available."""
    config = Config()
    fixes = flight_in_wind(90.0, 4.0, n_circles=8)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)

    assert wind.source == "circle-fit"
    assert wind.n_fit_circles > 0
    assert wind.n_circles > 0
    # The whole-flight fit is still reported, for comparison only.
    assert wind.fit_speed_kmh is not None
    assert wind.fit_from_deg is not None


def test_the_fit_never_sees_fewer_circles_than_centroid_differencing():
    """Why the fit leads: it uses every circle of every turn run, where
    differencing centres uses one fewer per run and nothing at all from a
    run holding a single circle. So it is never the worse-informed of the
    two, which is what makes an unconditional preference safe."""
    config = Config()
    for n in (2, 4, 8):
        fixes = flight_in_wind(90.0, 4.0, n_circles=n)
        series = compute_series(fixes, config)
        wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
        assert wind.n_fit_circles > wind.n_circles, (
            f"{n} circles: fit saw {wind.n_fit_circles}, "
            f"centroid pairs saw {wind.n_circles}"
        )


def test_both_methods_agree_on_direction_in_clean_conditions():
    config = Config()
    fixes = flight_in_wind(135.0, 4.0, n_circles=8)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
    assert wind.direction_agreement_deg is not None
    assert wind.direction_agreement_deg < 25


def test_one_circle_measures_the_wind():
    """The headline capability. Straight in, one circle, straight out:
    there is a single centre, so differencing centres has nothing to
    difference, and only the fit can speak. Six of the 28 real flights are
    shaped exactly like this and used to report no wind at all."""
    config = Config()
    fixes = glide_then_circle(210.0, 4.0)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)

    assert wind.n_circles == 0, "centroid differencing should have no pairs"
    assert wind.n_fit_circles == 1
    assert wind.source == "circle-fit"
    assert wind.speed_kmh == pytest.approx(4.0 * 3.6, abs=0.6)
    error = abs((wind.from_deg - 210.0 + 180) % 360 - 180)
    assert error < 8, f"wind direction off by {error:.0f} deg"
    # One circle still gets a real error bar, which is the other half of
    # the point -- previously this flight had a coarse bucket and no number.
    assert wind.speed_stderr_kmh is not None and wind.speed_stderr_kmh > 0
    # ...but no chi-square, because there is no second circle to check
    # against. Claiming one from a single measurement would be fiction.
    assert wind.fit_reduced_chi_square is None


def test_circles_are_split_by_heading_not_by_time():
    """A run of N full circles yields N-1 drift estimates, however the bank
    angle varied through it."""
    from flightdebrief.wind import _split_into_circles

    config = Config()
    fixes = flight_in_wind(90.0, 4.0, n_circles=8)
    series = compute_series(fixes, config)
    turns = find_turns(fixes, series, config)
    spans = _split_into_circles(
        series.heading_deg, turns[0].start_idx, turns[0].end_idx
    )
    assert len(spans) >= 6, f"expected ~8 circles, split into {len(spans)}"
    # Spans are consecutive and non-overlapping, so no sample is counted
    # into two circles.
    for (_, end), (start, _) in zip(spans, spans[1:]):
        assert start >= end


def test_the_interquartile_range_still_bounds_the_centroid_estimates():
    """Kept from before the fit existed, and still reported: it rests on no
    error model at all, so it is the one uncertainty figure here that
    cannot be wrong for a modelling reason. It brackets the centroid
    method's own estimates, not the fit's headline."""
    config = Config()
    fixes = flight_in_wind(90.0, 4.0, n_circles=8)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)

    assert wind.speed_p25_kmh is not None and wind.speed_p75_kmh is not None
    assert wind.speed_p25_kmh <= wind.drift_speed_kmh <= wind.speed_p75_kmh
    speeds = [d.drift_kmh for d in wind.circle_drifts]
    assert wind.speed_p25_kmh >= min(speeds)
    assert wind.speed_p75_kmh <= max(speeds)


def test_direction_consistency_is_high_in_a_steady_wind():
    config = Config()
    fixes = flight_in_wind(45.0, 4.0, n_circles=8)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
    assert wind.direction_consistency is not None
    assert wind.direction_consistency > 0.8
    assert wind.confidence == "good"


def test_bearings_are_averaged_as_vectors_not_numbers():
    """Two circles drifting toward 350 and 10 degrees average to north, not
    to south. Averaging bearings arithmetically is the classic bug here."""
    mean, consistency = _circular_mean(
        np.array([350.0, 10.0]), np.array([1.0, 1.0])
    )
    assert mean == pytest.approx(0.0, abs=0.5) or mean == pytest.approx(
        360.0, abs=0.5
    )
    assert consistency > 0.98


def test_scattered_bearings_report_low_consistency():
    mean, consistency = _circular_mean(
        np.array([0.0, 90.0, 180.0, 270.0]), np.ones(4)
    )
    assert consistency < 0.1, "opposing directions should cancel out"


def test_faster_circles_carry_more_weight():
    """A circle that barely drifted has a near-arbitrary bearing, so it
    should not pull the mean around as much as a fast one."""
    fast_east, _ = _circular_mean(
        np.array([90.0, 270.0]), np.array([20.0, 1.0])
    )
    assert fast_east == pytest.approx(90.0, abs=5)


def test_still_air_reports_no_wind():
    """The test that caught the real bug. Comparing two halves of a single
    circle measures the circle's geometry, not drift, and reported about
    17 km/h of wind in dead calm air. Measuring over whole circles gives
    zero, as it must."""
    config = Config()
    fixes = flight_in_wind(0.0, 0.0, n_circles=8)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
    assert wind.speed_kmh == pytest.approx(0.0, abs=0.5)
    # With no wind there is no direction either, and the scattered
    # per-circle bearings should say so rather than inventing one.
    assert wind.direction_consistency < 0.5
    assert wind.confidence == "low"


def test_a_straight_flight_falls_back_to_the_fit_and_says_so():
    """No circles means no direct measurement. Reporting the source is the
    point: a straight flight cannot pin down wind, and the figure shown
    should carry that caveat."""
    config = Config()
    lat, alt = 28.0, 1500.0
    fixes = []
    for i in range(200):
        lat += 10.0 / M_PER_DEG_LAT
        alt -= 1.0
        fixes.append(
            Fix(t_s=i, lat=lat, lon=83.0, pressure_alt_m=alt, gnss_alt_m=alt, valid="A")
        )
    series_fixes = FixSeries.from_fixes(fixes)
    series = compute_series(series_fixes, config)
    turns = find_turns(series_fixes, series, config)
    wind = estimate_wind(series_fixes, series, turns, config)

    assert wind.n_circles == 0
    assert wind.source == "whole-flight fit"
    assert wind.confidence == "low"
    assert wind.speed_p25_kmh is None
    assert wind.direction_consistency is None


def test_confidence_needs_several_agreeing_circles():
    config = Config()
    many = flight_in_wind(90.0, 4.0, n_circles=8)
    few = flight_in_wind(90.0, 4.0, n_circles=2)
    for fixes, expected in ((many, "good"), (few, ("moderate", "low"))):  # noqa: E501
        series = compute_series(fixes, config)
        wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
        if isinstance(expected, tuple):
            assert wind.confidence in expected
        else:
            assert wind.confidence == expected


def test_too_few_fixes_does_not_crash():
    config = Config()
    fixes = FixSeries.from_fixes(
        [
            Fix(t_s=i, lat=28.0, lon=83.0, pressure_alt_m=1500.0,
                gnss_alt_m=1500.0, valid="A")
            for i in range(5)
        ]
    )
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, [], config)
    assert wind.speed_kmh is None
    assert wind.source == "none"
    assert wind.confidence == "low"


# ---------------------------------------------------------------------------
# The per-circle least-squares fit.
#
# A fit handed its own model and noiseless data must return the answer
# exactly. These first tests are tight on purpose: a tolerance loose enough
# to feel comfortable is a tolerance that would pass a broken fit.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("wind_ms", [0.0, 0.5, 2.0, 4.0, 6.5, 10.0])
@pytest.mark.parametrize("from_deg", [0.0, 73.0, 185.0, 299.0])
def test_fit_recovers_wind_exactly_on_a_noiseless_circle(wind_ms, from_deg):
    """Across wind speeds and every quadrant of direction, nil wind
    included. Nil wind is the case that matters most: the estimator this
    module replaced reported 19 km/h in dead calm, and no amount of
    accuracy at 5 m/s would have caught that."""
    config = Config()
    speed, recovered_from, _ = fitted_wind(
        config, wind_from_deg=from_deg, wind_ms=wind_ms
    )
    assert speed == pytest.approx(wind_ms, abs=1e-6)
    if wind_ms > 0:
        error = abs((recovered_from - from_deg + 180) % 360 - 180)
        assert error < 1e-3, f"direction off by {error:.2e} deg"


def test_nil_wind_fits_to_identically_zero():
    """Stated separately from the sweep above because it is the one
    assertion that the model carries the wind as a free parameter rather
    than as a statistic of the geometry. Over a circle in still air the
    drift term is free to come out at zero, and it does -- to machine
    precision, at every radius and turn rate."""
    config = Config()
    for radius in (15.0, 40.0, 90.0):
        for period in (14.0, 22.0, 34.0):
            for sense in (1, -1):
                speed, _, _ = fitted_wind(
                    config, wind_from_deg=0.0, wind_ms=0.0,
                    radius_m=radius, period_s=period, sense=sense,
                )
                # 1e-7 m/s is 0.4 micrometres per hour. The bound is this
                # tight because the only thing between zero and here is
                # the conditioning of a 7x7 inverse -- anything the fit
                # could mistake for wind would be orders of magnitude up.
                assert speed < 1e-7, (
                    f"R={radius} T={period} sense={sense} invented "
                    f"{speed * 3.6:.6f} km/h of wind out of still air"
                )


@pytest.mark.parametrize("radius_m", [15.0, 30.0, 60.0, 120.0])
@pytest.mark.parametrize("period_s", [12.0, 22.0, 40.0])
def test_fit_is_independent_of_circle_size_and_turn_rate(radius_m, period_s):
    config = Config()
    speed, from_deg, _ = fitted_wind(
        config, wind_from_deg=135.0, wind_ms=3.5,
        radius_m=radius_m, period_s=period_s,
    )
    assert speed == pytest.approx(3.5, abs=1e-5)
    assert abs((from_deg - 135.0 + 180) % 360 - 180) < 1e-2


@pytest.mark.parametrize("dt_s", [1.0, 1.5, 2.0])
def test_fit_is_independent_of_the_fix_interval(dt_s):
    """These logs are nominally 1 Hz but carry 2-3 s gaps, and every rate in
    this package divides by real elapsed time rather than an assumed
    cadence. The fit has to as well -- it takes t from the fixes."""
    config = Config()
    speed, from_deg, _ = fitted_wind(
        config, wind_from_deg=20.0, wind_ms=5.0, period_s=30.0, dt_s=dt_s
    )
    assert speed == pytest.approx(5.0, abs=1e-5)
    assert abs((from_deg - 20.0 + 180) % 360 - 180) < 1e-2


@pytest.mark.parametrize("climb_ms", [-2.0, 0.0, 1.0, 4.0])
def test_climb_rate_cannot_touch_the_wind(climb_ms):
    """The fit is purely horizontal, so a flight climbing at 4 m/s and one
    sinking at 2 must give the same wind off the same ground track. Worth
    asserting rather than assuming: a vertical term leaking into a
    horizontal fit is a plausible mistake, and a real circle's bank angle
    genuinely does change with climb rate."""
    config = Config()
    fixes = glide_then_circle(300.0, 3.0, n_circles=2.4, climb_ms=climb_ms)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
    assert wind.source == "circle-fit"
    assert wind.speed_kmh == pytest.approx(3.0 * 3.6, abs=0.4)
    assert abs((wind.from_deg - 300.0 + 180) % 360 - 180) < 8


@pytest.mark.parametrize("sense", [1, -1])
def test_the_answer_does_not_depend_on_which_way_the_pilot_turns(sense):
    """Wind does not care about turn direction and circle geometry does, so
    this is the cheapest test separating the two. Every bug in this family
    -- the semicircle-centroid bug, a partial arc aliasing onto the drift
    term -- reverses sign with the sense of rotation."""
    config = Config()
    speed, from_deg, _ = fitted_wind(
        config, wind_from_deg=45.0, wind_ms=4.0, sense=sense
    )
    assert speed == pytest.approx(4.0, abs=1e-5)
    assert abs((from_deg - 45.0 + 180) % 360 - 180) < 1e-2


def test_the_fit_is_not_sensitive_to_where_the_circle_starts():
    """The rotation rate is found by a bracketed search with the geometry
    profiled out, so there is no starting guess for the centre to get
    wrong. Entering the circle at any phase must give the same wind."""
    config = Config()
    answers = [
        fitted_wind(config, wind_from_deg=160.0, wind_ms=3.0,
                    start_phase=phase)[0]
        for phase in np.linspace(0.0, 2 * np.pi, 9)
    ]
    assert max(answers) - min(answers) < 1e-6, answers


# ---------------------------------------------------------------------------
# Ill-conditioning: the cases where the fit has to refuse to answer.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("turns", [0.4, 0.5, 0.7, 0.85])
def test_a_partial_arc_is_rejected_rather_than_fitted(turns):
    """Not merely imprecise -- BIASED. Over a part circle the circle's own
    geometry aliases onto the drift term, so a radius that breathes through
    the turn (any pilot centring a thermal) pulls the answer: a synthetic
    +-20% breathing radius reads a true 4.0 m/s wind as 2.4 m/s low over
    half a turn, against 0.08 low over a complete one. Down-weighting a
    partial arc would be the wrong remedy -- the error is in the mean, not
    in the spread, so no error bar can absorb it.
    """
    config = Config()
    t, x, y, sense = drifting_circle(
        wind_from_deg=90.0, wind_ms=4.0, turns=turns
    )
    assert _fit_one_circle(t, x, y, sense, config) is None, (
        f"{turns * 360:.0f} deg of arc was accepted as a circle"
    )


def test_the_sweep_floor_bites_where_it_is_configured():
    """A threshold that fires somewhere near its configured value is a
    threshold nobody can reason about."""
    config = Config()
    below = drifting_circle(wind_from_deg=90.0, wind_ms=4.0, turns=0.88)
    above = drifting_circle(wind_from_deg=90.0, wind_ms=4.0, turns=0.96)
    assert _fit_one_circle(below[0], below[1], below[2], below[3], config) is None
    assert _fit_one_circle(above[0], above[1], above[2], above[3], config) is not None


def test_a_radius_too_large_to_be_a_circle_is_rejected():
    """At a few hundred metres the sinusoid is so flat across one span that
    it is nearly degenerate with the straight drift term: radius trades
    against wind almost freely, and the formal covariance would be the only
    thing between that and a confident wrong number. Refuse rather than
    lean on the covariance."""
    config = Config()
    t, x, y, sense = drifting_circle(
        wind_from_deg=90.0, wind_ms=4.0, radius_m=400.0
    )
    assert _fit_one_circle(t, x, y, sense, config) is None


def test_a_radius_too_small_to_be_a_circle_is_rejected():
    """Below the GPS error's own scale the radius is fitting noise."""
    config = Config()
    t, x, y, sense = drifting_circle(
        wind_from_deg=90.0, wind_ms=4.0, radius_m=4.0, noise_m=2.0
    )
    assert _fit_one_circle(t, x, y, sense, config) is None


def test_a_figure_of_eight_is_rejected_by_the_residual_gate():
    """A pilot S-ing along a ridge accumulates 360 degrees of heading change
    without ever flying a circle, so the splitter hands the fit a span that
    is not its model at all. Parameters still come back and they describe
    nothing; the residual is what catches it."""
    config = Config()
    t = np.arange(0.0, 44.0, 1.0)
    omega = 2 * np.pi / 22.0
    # The across-track term runs at twice the along-track rate: a
    # figure-of-eight, not a circle.
    x = 100.0 + 40.0 * np.sin(omega * t)
    y = -50.0 + 40.0 * np.sin(2 * omega * t) + 3.0 * t
    assert _fit_one_circle(t, x, y, 1.0, config) is None


def test_too_few_fixes_to_constrain_seven_parameters_is_rejected():
    """Seven free parameters need more than a handful of fixes, and a sparse
    log is exactly where a fit would otherwise draw a beautiful circle
    through five points."""
    config = Config()
    t, x, y, sense = drifting_circle(
        wind_from_deg=90.0, wind_ms=4.0, period_s=22.0, dt_s=3.0
    )
    assert len(t) < config.wind_fit_min_fixes
    assert _fit_one_circle(t, x, y, sense, config) is None


def test_a_flight_of_shallow_arcs_gets_low_confidence_not_a_number():
    """The failure mode worth protecting against: a pilot making 150-250
    degree turns and never completing a circle. Nothing here can measure
    the wind on that, and saying so beats stretching for coverage."""
    config = Config()
    lat0, lon0 = 28.0, 83.0
    x = y = 0.0
    alt = 1800.0
    fixes = []
    for step in range(300):
        # Reverse every 14 s: plenty of heading change, never a circle.
        sense = 1.0 if (step // 14) % 2 == 0 else -1.0
        heading = sense * 2 * np.pi * (step % 14) / 22.0
        x += 9.5 * np.sin(heading) + 1.0
        y += 9.5 * np.cos(heading) + 1.0
        alt -= 0.8
        fixes.append(
            Fix(t_s=step, lat=lat0 + y / M_PER_DEG_LAT,
                lon=lon0 + x / M_PER_DEG_LON, pressure_alt_m=alt,
                gnss_alt_m=alt, valid="A")
        )
    arcs = FixSeries.from_fixes(fixes)
    series = compute_series(arcs, config)
    wind = estimate_wind(arcs, series, find_turns(arcs, series, config), config)
    assert wind.n_fit_circles == 0
    assert wind.source in {"whole-flight fit", "circle-drift"}
    assert wind.confidence == "low"


# ---------------------------------------------------------------------------
# The uncertainty. A real error bar is the new claim this module makes, so
# it is tested as a claim rather than taken on faith.
# ---------------------------------------------------------------------------


def test_the_stated_error_covers_the_actual_error_under_noise():
    """The calibration test. Over many noisy circles with a known wind, the
    error divided by the stated standard error has to behave like a
    z-score. An optimistic error bar blows past 1.64 at the 90th
    percentile, which is precisely how a least-squares fit ships a
    confidently wrong number."""
    config = Config(wind_fit_stderr_inflation=1.0)
    zs = []
    for seed in range(200):
        t, x, y, sense = drifting_circle(
            wind_from_deg=60.0, wind_ms=4.0, noise_m=3.0, seed=seed
        )
        result = _fit_one_circle(t, x, y, sense, config)
        if result is None:
            continue
        drift, covariance, _ = result
        speed = float(np.hypot(*drift))
        along = drift / speed
        stderr = float(np.sqrt(along @ covariance @ along))
        zs.append((speed - 4.0) / stderr)
    zs = np.abs(np.array(zs))
    assert len(zs) > 150
    # Generous bounds: this is here to catch an error bar wrong by a factor,
    # not to assert normality to three places. The 1.64 of an exact normal
    # sits comfortably inside.
    assert np.percentile(zs, 90) < 2.5, (
        f"stated error is optimistic: 90th percentile |z| = "
        f"{np.percentile(zs, 90):.2f}"
    )
    assert np.mean(zs > 3) < 0.05


def test_the_stated_error_carries_the_inflation_factor():
    """GPS error is autocorrelated and the pilot's radius breathes, so the
    textbook covariance is optimistic by a measured ~4.5x. The factor is
    applied once, inside the module, so the reported figure is the honest
    one -- and it has to be visible in the output rather than documented
    and forgotten."""
    config = Config()
    plain = Config(wind_fit_stderr_inflation=1.0)
    fixes = glide_then_circle(90.0, 4.0, n_circles=2.4)
    series = compute_series(fixes, config)
    turns = find_turns(fixes, series, config)
    wide = estimate_wind(fixes, series, turns, config)
    narrow = estimate_wind(fixes, series, turns, plain)

    assert wide.speed_kmh == pytest.approx(narrow.speed_kmh, rel=1e-9), (
        "inflation must widen the error bar, never move the estimate"
    )
    assert wide.speed_stderr_kmh == pytest.approx(
        narrow.speed_stderr_kmh * config.wind_fit_stderr_inflation, rel=1e-6
    )


def test_a_noiseless_circle_does_not_claim_zero_uncertainty():
    """A fit handed its own model exactly reports a zero residual, and a
    zero residual means a zero error bar and unlimited confidence. Real
    positions are never that good, so the residual feeding the covariance
    is floored at the GPS noise level."""
    config = Config()
    _, _, stderr = fitted_wind(config, wind_from_deg=90.0, wind_ms=4.0)
    # Order of magnitude only: a metre of position noise over a 22 s circle
    # cannot pin the drift to better than centimetres per second.
    assert stderr > 0.01


def test_nil_wind_reports_a_speed_but_refuses_a_direction():
    """Calm air has a speed -- well determined, near zero -- and no
    direction at all. Reporting a bearing for it would be the same mistake
    as the old estimator's 19 km/h: inventing structure that is not
    there."""
    config = Config()
    fixes = glide_then_circle(0.0, 0.0, n_circles=4.4)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)

    assert wind.source == "circle-fit"
    assert wind.speed_kmh == pytest.approx(0.0, abs=0.3)
    assert wind.confidence == "low", "nil wind is not a resolved wind vector"
    assert wind.from_stderr_deg is None, (
        "a direction good to +- 180 degrees is not a direction"
    )


def test_disagreeing_circles_widen_the_error_rather_than_narrow_it():
    """Averaging n circles shrinks the stated error as 1/sqrt(n), which is
    only honest if they really agree. Where they scatter more than their own
    error bars allow -- the wind genuinely varied, or the bars are still
    optimistic -- the reduced chi-square exceeds 1 and the combined error is
    scaled up by its square root. The alternative is false precision that
    grows with flight length.
    """
    from flightdebrief.wind import _combine_circles

    tight = np.array([[0.01, 0.0], [0.0, 0.01]])
    agreeing = [np.array([3.0, 0.0]), np.array([3.02, 0.01])]
    scattered = [np.array([3.0, 0.0]), np.array([5.0, 1.5])]

    _, agree_cov, agree_chi = _combine_circles(agreeing, [tight, tight])
    _, scatter_cov, scatter_chi = _combine_circles(scattered, [tight, tight])

    assert agree_chi < 1.0
    assert scatter_chi > 10.0
    assert scatter_cov[0, 0] > agree_cov[0, 0] * 10
    # Circles agreeing better than chance does not license claiming less
    # error than the model supports, so the scaling is one-way.
    assert agree_cov[0, 0] == pytest.approx(tight[0, 0] / 2.0, rel=1e-9)


def test_a_tight_circle_outweighs_a_sloppy_one():
    """Inverse-variance weighting, so a clean circle is not dragged around
    by a noisy one. A plain mean of these two would land halfway."""
    from flightdebrief.wind import _combine_circles

    tight = np.eye(2) * 0.01
    sloppy = np.eye(2) * 4.0
    mean, _, _ = _combine_circles(
        [np.array([3.0, 0.0]), np.array([9.0, 0.0])], [tight, sloppy]
    )
    assert mean[0] == pytest.approx(3.0, abs=0.1)


def test_the_speed_error_shrinks_as_circles_accumulate():
    """More circles in the same wind have to tighten the answer -- the one
    direction the uncertainty is allowed to move on its own."""
    config = Config()
    errors = []
    for n in (1.4, 3.4, 7.4):
        fixes = glide_then_circle(90.0, 4.0, n_circles=n)
        series = compute_series(fixes, config)
        wind = estimate_wind(
            fixes, series, find_turns(fixes, series, config), config
        )
        errors.append(wind.speed_stderr_kmh)
    assert errors[0] > errors[1] > errors[2], errors


def test_rejected_circles_are_counted_not_hidden():
    """How many circles the fit threw away is itself information: a flight
    where most were rejected was an S-turning flight, and its wind figure
    deserves less trust than the circle count alone suggests. Every record
    kept must also satisfy every gate, so a future loosened gate shows up
    here rather than quietly in the output."""
    config = Config()
    fixes = glide_then_circle(90.0, 4.0, n_circles=2.4)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
    assert wind.n_fit_circles >= 1
    assert len(wind.circle_fits) == wind.n_fit_circles
    for record in wind.circle_fits:
        assert record.drift_stderr_kmh > 0
        assert config.wind_fit_min_radius_m <= record.radius_m
        assert record.radius_m <= config.wind_fit_max_radius_m
        assert record.swept_deg >= config.wind_fit_min_sweep_deg
        assert record.residual_rms_m <= config.wind_fit_max_residual_m

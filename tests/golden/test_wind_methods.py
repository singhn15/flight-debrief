"""Wind: the three methods checked against each other on the real flights.

The unit tests prove the per-circle fit recovers a wind that was injected
into a synthetic circle. That is necessary and not sufficient: the
synthetic circle is the fit's own model, so of course the fit inverts it.
What these tests add is the part a synthetic cannot -- real GPS error, a
real pilot's wandering radius, real air.

There is no truth to compare against on a real flight, so every test here
is a *consistency* test between measurements that must agree if they are
measuring wind, and need not agree if they are measuring anything else.
The strongest is `test_the_fit_has_no_handedness`: wind does not care which
way the pilot turns, and every artefact in this family does.

Frozen expectations are deliberately stated as bounds with the measured
value in the message, not as the measured value with a tolerance. A
snapshot of what the code currently does is the project's own documented
failure mode -- tests confirming the author's belief instead of checking
what is true.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from flightdebrief.analysis import analyze, choose_altitude_source
from flightdebrief.config import Config
from flightdebrief.geo import local_xy
from flightdebrief.parser import parse_igc
from flightdebrief.segments import find_turns
from flightdebrief.series import compute_series
from flightdebrief.trim import detect_trim
from flightdebrief.wind import (
    _centroid,
    _fit_one_circle,
    _split_into_circles,
)

from ..conftest import REAL_FLIGHTS, requires_real_flights

pytestmark = requires_real_flights


def _bearing_gap(a: float, b: float) -> float:
    return float(abs((a - b + 180) % 360 - 180))


@pytest.fixture(scope="module")
def winds() -> list:
    config = Config()
    return [analyze(path, config).wind for path in REAL_FLIGHTS]


@pytest.fixture(scope="module")
def fitted_circles() -> list[dict]:
    """Every full circle on every real flight, fitted on its own.

    Carries the turn sense and which run it came from, which is what lets
    the handedness and same-run tests below slice it.
    """
    config = Config()
    out: list[dict] = []
    for path in REAL_FLIGHTS:
        flight = parse_igc(path)
        fixes, _ = choose_altitude_source(flight.fixes)
        trim = detect_trim(compute_series(fixes, config), config)
        air = fixes.slice(trim.launch_idx, trim.landing_idx)
        series = compute_series(air, config)
        lat0, lon0 = float(np.mean(air.lat)), float(np.mean(air.lon))
        x, y = local_xy(air.lat, air.lon, lat0, lon0)
        t = air.t_s.astype(float)
        for turn in find_turns(air, series, config):
            if abs(turn.degrees_turned) < config.wind_min_circle_deg_for_drift:
                continue
            sense = 1.0 if turn.degrees_turned >= 0 else -1.0
            for a, b in _split_into_circles(
                series.heading_deg, turn.start_idx, turn.end_idx
            ):
                result = _fit_one_circle(
                    t[a : b + 1], x[a : b + 1], y[a : b + 1], sense, config
                )
                if result is None:
                    continue
                out.append(
                    {
                        "flight": path.stem,
                        "run": turn.start_idx,
                        "sense": sense,
                        "drift": result[0],
                        "cov": result[1] * config.wind_fit_stderr_inflation**2,
                        "span": (a, b),
                        "centroid": _centroid(x, y, t, a, b),
                        "diag": result[2],
                    }
                )
    return out


# ---------------------------------------------------------------------------
# Does the fit agree with the method it is replacing?
# ---------------------------------------------------------------------------


def test_the_two_circle_methods_agree_on_every_flight_that_has_both(winds):
    """The headline cross-check. Differencing two circle centroids and
    solving normal equations over a drifting-circle model share nothing but
    the projection to local metres, so systematic agreement is evidence and
    not tautology.

    Measured over the 20 flights where both speak: median speed gap 1.4
    km/h, median direction gap 14 degrees, 70% inside 30 degrees.
    """
    both = [w for w in winds if w.source == "circle-fit" and w.drift_speed_kmh]
    assert len(both) >= 15, f"only {len(both)} flights with both methods"

    speed_gaps = np.array([abs(w.speed_kmh - w.drift_speed_kmh) for w in both])
    dir_gaps = np.array([w.drift_agreement_deg for w in both])

    assert np.median(speed_gaps) < 2.5, (
        f"median speed gap {np.median(speed_gaps):.2f} km/h between the two "
        "circle methods -- they should be measuring the same wind"
    )
    assert np.median(dir_gaps) < 25, (
        f"median direction gap {np.median(dir_gaps):.1f} deg"
    )
    assert np.mean(dir_gaps < 45) > 0.75, (
        f"only {np.mean(dir_gaps < 45) * 100:.0f}% of directions within 45 deg"
    )
    # Correlated across flights, not merely close on average: a constant
    # would also sit close to a median without tracking windy days.
    fitted = np.array([w.speed_kmh for w in both])
    drifted = np.array([w.drift_speed_kmh for w in both])
    correlation = float(np.corrcoef(fitted, drifted)[0, 1])
    assert correlation > 0.4, (
        f"the two methods correlate at only {correlation:.2f} across flights"
    )


def test_neither_circle_method_is_biased_against_the_other(fitted_circles):
    """Per flight the fit reads about 1 km/h above centroid differencing,
    which looks like a bias and is not: the two methods see different
    circles, because centroid differencing is blind to a run holding one.

    Restricted to the SAME circle pairs, so sampling cannot explain a gap,
    the difference is +0.30 km/h with a standard error of 0.24 -- t = 1.2,
    no detectable bias. This is the test that distinguishes the two
    explanations, and it is the reason the per-flight gap is not treated as
    evidence against either method.
    """
    config = Config()
    by_run: dict[tuple, list[dict]] = {}
    for circle in fitted_circles:
        by_run.setdefault((circle["flight"], circle["run"]), []).append(circle)

    diffs = []
    for group in by_run.values():
        for first, second in zip(group, group[1:]):
            cx1, cy1, t1 = first["centroid"]
            cx2, cy2, t2 = second["centroid"]
            span = max(t2 - t1, 1.0)
            centroid = np.array([(cx2 - cx1) / span, (cy2 - cy1) / span])
            fitted = (first["drift"] + second["drift"]) / 2.0
            diffs.append(float(np.hypot(*fitted) - np.hypot(*centroid)))

    diffs = np.array(diffs)
    assert len(diffs) >= 30, f"only {len(diffs)} same-run pairs"
    stderr = diffs.std(ddof=1) / np.sqrt(len(diffs))
    t_stat = diffs.mean() / stderr
    assert abs(t_stat) < 3.0, (
        f"the fit reads {diffs.mean() * 3.6:+.2f} km/h against centroid "
        f"differencing on the same circles (t = {t_stat:+.2f}) -- that is a "
        "systematic difference between the methods, not sampling"
    )


# ---------------------------------------------------------------------------
# The strongest check: wind has no handedness, circle geometry does.
# ---------------------------------------------------------------------------


def test_the_fit_has_no_handedness(fitted_circles):
    """Wind does not care which way the pilot turns. Circle geometry does:
    the semicircle-centroid bug, a partial arc aliasing onto the drift
    term, an entry transient -- every one of them reverses sign with the
    sense of rotation, so a geometric artefact shows up as a consistent
    offset between left-hand and right-hand circles, flight after flight.

    Measured over 160 right-hand and 124 left-hand circles on 16 flights
    that flew at least two of each: right minus left is +0.26 m/s east
    (t = 0.85) and +0.11 m/s north (t = 0.94). No handedness.

    For scale, the bug this module replaced put 1.27 radii between two
    opposing half-circle centroids -- 5.3 m/s on a 36 m circle over 22 s.
    It would have been unmissable here.
    """
    per_flight: dict[str, dict[float, list]] = {}
    for circle in fitted_circles:
        per_flight.setdefault(circle["flight"], {1.0: [], -1.0: []})
        per_flight[circle["flight"]][circle["sense"]].append(circle["drift"])

    gaps = []
    for groups in per_flight.values():
        right, left = groups[1.0], groups[-1.0]
        if len(right) < 2 or len(left) < 2:
            continue
        gaps.append(np.mean(right, axis=0) - np.mean(left, axis=0))

    gaps = np.array(gaps)
    assert len(gaps) >= 10, f"only {len(gaps)} flights with both senses"
    for axis, name in ((0, "east"), (1, "north")):
        column = gaps[:, axis]
        stderr = column.std(ddof=1) / np.sqrt(len(column))
        t_stat = column.mean() / stderr
        assert abs(t_stat) < 3.0, (
            f"right-hand circles read {column.mean():+.3f} m/s {name} of "
            f"left-hand ones (t = {t_stat:+.2f}) -- consistent across "
            "flights, so the fit is picking up circle geometry, not wind"
        )
        # Independently of significance, a geometric artefact would be
        # large. 1.27 radii over one circle is metres per second.
        assert abs(column.mean()) < 1.5, (
            f"right-minus-left {name} drift averages "
            f"{column.mean():+.3f} m/s, far too large to be air"
        )


# ---------------------------------------------------------------------------
# Is the stated uncertainty honest on real data?
# ---------------------------------------------------------------------------


def test_circles_in_one_run_agree_within_their_stated_errors(fitted_circles):
    """Two circles inside one turn run see very nearly the same wind, so
    their disagreement is the measurement error -- and it has to be
    consistent with the error bars the module prints.

    This is what `wind_fit_stderr_inflation` is calibrated against: the raw
    covariance claims 0.21 m/s where the circles differ by 1.15, hence the
    4.5x. If this test fails upward the factor is too small; if it fails
    far downward the figures have gone needlessly pessimistic, which is its
    own kind of dishonest.
    """
    by_run: dict[tuple, list[dict]] = {}
    for circle in fitted_circles:
        by_run.setdefault((circle["flight"], circle["run"]), []).append(circle)

    zs = []
    for group in by_run.values():
        for first, second in zip(group, group[1:]):
            gap = first["drift"] - second["drift"]
            covariance = first["cov"] + second["cov"]
            zs.append(float(np.sqrt(gap @ np.linalg.inv(covariance) @ gap)))

    zs = np.array(zs)
    assert len(zs) >= 30, f"only {len(zs)} same-run pairs"
    median = float(np.median(zs))
    # A correctly scaled 2-d gap has a median around 1.18. Real pairs also
    # carry genuine air motion, so the band is loose on the high side --
    # but a median above 3 would mean the printed error bars are a factor
    # out and the confidence levels cannot be trusted.
    assert median < 3.0, (
        f"circles in one run disagree by a median {median:.2f} of their "
        "combined stated error -- the error bars are optimistic"
    )
    assert median > 0.2, (
        f"median normalised gap only {median:.2f} -- the error bars have "
        "become so wide they carry no information"
    )


@pytest.mark.parametrize("flight_path", REAL_FLIGHTS, ids=lambda p: p.stem)
def test_every_flights_wind_is_physically_plausible(flight_path: Path):
    """Independent of any snapshot: bounds that a real Pokhara afternoon
    has to satisfy whatever the code currently prints.
    """
    wind = analyze(flight_path, Config()).wind

    assert wind.source in {
        "circle-fit", "circle-drift", "whole-flight fit", "none",
    }
    assert wind.confidence in {"good", "moderate", "low"}

    if wind.speed_kmh is not None:
        # A paraglider thermalling in 50 km/h of wind is not a flight that
        # happened; 0 is allowed, since calm is real.
        assert 0.0 <= wind.speed_kmh < 50.0, f"implausible {wind.speed_kmh}"
        assert 0.0 <= wind.from_deg < 360.0

    if wind.source == "circle-fit":
        assert wind.n_fit_circles >= 1
        assert wind.speed_stderr_kmh is not None
        assert wind.speed_stderr_kmh > 0.0
        # An error bar wider than the estimate means the wind is not
        # resolved, and that has to be reflected in the confidence rather
        # than printed as a figure.
        if wind.speed_stderr_kmh * 2 > wind.speed_kmh:
            assert wind.confidence != "good"
        assert wind.fit_residual_rms_m is not None
        assert 0.0 < wind.fit_residual_rms_m <= Config().wind_fit_max_residual_m
        for record in wind.circle_fits:
            # Paraglider thermalling radii. Anything outside this is a
            # course change the turn detector mislabelled.
            assert 10.0 <= record.radius_m <= 150.0
            assert 2.0 <= abs(record.turn_rate_deg_s) <= 60.0
    else:
        # Nothing to fit means nothing to be confident about.
        assert wind.n_fit_circles == 0
        assert wind.confidence == "low"


def test_the_fit_covers_more_flights_than_centroid_differencing(winds):
    """The whole point of the exercise, asserted as coverage.

    Centroid differencing speaks on 20 of the 28 flights; the fit speaks on
    26. The two it cannot reach never complete a single circle -- a
    12-minute sledder and an 8-turn flight of shallow arcs -- so they keep
    the whole-flight inference at low confidence, which is the honest
    answer and not a gap to be closed by loosening a gate.
    """
    n_drift = sum(1 for w in winds if w.n_circles > 0)
    n_fit = sum(1 for w in winds if w.n_fit_circles > 0)
    assert n_fit > n_drift, (
        f"the fit reaches {n_fit} flights, centroid differencing {n_drift}"
    )
    # Every flight centroid differencing can do, the fit can do: it uses
    # each circle of every run where the other uses one fewer.
    for wind in winds:
        if wind.n_circles > 0:
            assert wind.n_fit_circles > 0, (
                "centroid differencing found circle pairs where the fit "
                "found no usable circle at all"
            )
        assert wind.n_fit_circles >= wind.n_circles


def test_a_flight_that_never_climbed_still_yields_a_wind():
    """The 9 November flight: 11 minutes, no net gain, 11 m of total climb,
    and ten turns of which seven are 162-228 degree arcs that complete no
    circle. Centroid differencing gets nothing from it.

    Three turns do close a circle, and they alternate sense -- right, left,
    right -- which makes them a handedness test in miniature on the one
    flight where it matters: the drifts point toward 242, 262 and 282
    degrees, consistent despite the rotation reversing. The result is
    5.9 +- 0.7 km/h from 074, reduced chi-square 1.5.

    Named explicitly because this wind is used downstream to convert ground
    speed to airspeed for a calm-air polar, so if it ever stops being
    measurable the right outcome is this test failing rather than a number
    quietly appearing.
    """
    path = next(
        (p for p in REAL_FLIGHTS if p.stem.endswith("20261109-132055")), None
    )
    if path is None:
        pytest.skip("the 9 November flight is not in raw-igc/")

    analysis = analyze(path, Config())
    wind = analysis.wind

    # The premise: the pilot never climbed.
    assert analysis.metrics.total_climb_m < 50
    # The premise: centroid differencing cannot reach it.
    assert wind.n_circles == 0

    assert wind.source == "circle-fit"
    assert wind.n_fit_circles >= 3
    assert wind.confidence in {"good", "moderate"}
    assert 2.0 < wind.speed_kmh < 12.0
    assert wind.speed_stderr_kmh < 2.0
    assert wind.from_stderr_deg is not None and wind.from_stderr_deg < 25

    # Both senses of rotation are represented, and they agree. On a flight
    # of shallow arcs this is the check that the three circles are circles.
    senses = {np.sign(record.turn_rate_deg_s) for record in wind.circle_fits}
    assert senses == {1.0, -1.0}, "expected circles in both directions"
    bearings = [record.drift_toward_deg for record in wind.circle_fits]
    spread = max(
        _bearing_gap(a, b) for a in bearings for b in bearings
    )
    assert spread < 60, (
        f"the three circles' drifts spread over {spread:.0f} deg, which is "
        "too much to call one wind"
    )
    # Circles scattering no worse than their error bars claim.
    assert wind.fit_reduced_chi_square is not None
    assert wind.fit_reduced_chi_square < 6.0

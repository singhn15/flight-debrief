"""The calm-air detector, pointed at every real flight in the logbook.

The unit tests prove the fit returns the right answer on synthetic air whose
answer is known. They cannot show that the *gates* are set anywhere useful,
because a synthetic flight is as calm or as boomy as it was written to be.
That question only has an answer on real days, and the useful form of it is
the negative one: a detector that finds calm air on a boomy day is broken.

So these tests mostly assert rejections. 19 of these 28 flights have
detected thermals in them; every one must be thrown out, and the reason has
to be the air rather than an accident of flight length. That outcome was not
knowable in advance, which is exactly what makes it worth freezing: this
project's recurring failure has been tests that confirmed what the author
expected instead of checking what was true.

The one positive assertion is on the flight the pilot nominated as a
smooth-air glide (9 November). Their account was "I did not climb at all and
went straight from take off to landing", plus one brief moment of about
+0.14 m/s that they did not turn in. The data agrees, and the detector is
checked against that recollection as independent ground truth: it has to
find the moment, and it has to be small enough not to disqualify the flight.
"""
from __future__ import annotations

import pytest

from flightdebrief.analysis import analyze
from flightdebrief.config import Config

from ..conftest import RAW_IGC, REAL_FLIGHTS, requires_real_flights

pytestmark = requires_real_flights

# The pilot's nominated smooth-air glide.
NOMINATED = "nishant.20261109-132055.igc"


@pytest.fixture(scope="module")
def polars() -> dict[str, object]:
    return {path.name: analyze(path, Config()).polar for path in REAL_FLIGHTS}


@pytest.mark.parametrize("flight_path", REAL_FLIGHTS, ids=lambda p: p.stem)
def test_a_flight_with_thermals_is_never_called_calm(flight_path):
    """The core negative. The thermal detector is conservative, so anything
    it finds is real convection, and real convection means the vario is
    measuring the air rather than the wing."""
    polar = analyze(flight_path, Config()).polar
    if polar.calm.n_thermals > 0:
        assert not polar.calm.is_calm, (
            f"{flight_path.name} has {polar.calm.n_thermals} thermal(s) and was "
            "still called calm air"
        )
        assert polar.segments == [], "a thermic flight contributed glide segments"
        assert polar.point is None


def test_most_of_the_logbook_is_rejected(polars):
    """A sanity bound on the gates as a whole. This is a Himalayan site
    flown at midday: if the detector liked most of these flights it would be
    measuring thermals and calling them a polar. Equally, if it liked none
    of them the gates would be unreachable and the feature dead."""
    calm = [name for name, polar in polars.items() if polar.calm.is_calm]
    assert 1 <= len(calm) <= 6, f"{len(calm)} of {len(polars)} flights called calm: {calm}"
    assert len(calm) < len(polars) / 3


def test_the_calm_flights_are_the_ones_that_found_no_lift(polars):
    """Cross-check against a metric the detector does not look at.

    `best_sustained_lift_ms` is one of its own gates, so agreeing with it
    proves nothing. The share of airborne time spent climbing is computed
    independently from duration-weighted vario, and a flight the detector
    calls calm had better have spent almost none of itself going up.
    """
    for name, polar in polars.items():
        if polar.calm.is_calm:
            assert polar.calm.climb_time_share_pct < 3.0, name
            assert polar.calm.height_regain_pct < 5.0, name


def test_calm_is_not_just_a_proxy_for_a_short_flight(polars):
    """The gate that would be easiest to pass by accident.

    Short flights are calm-ish on average because a sledder is what a dead
    day produces, so a detector keyed on duration would look right for the
    wrong reason. The check: there must be short flights it rejects. On this
    logbook there are several under 20 minutes with real lift in them.
    """
    short_and_rejected = [
        name
        for name, polar in polars.items()
        if not polar.calm.is_calm and polar.calm.n_thermals == 0
    ]
    assert short_and_rejected, (
        "every rejection came from the thermal count, so the other gates are "
        "doing no work and could be wrong without anyone noticing"
    )


def test_a_rejection_always_says_why(polars):
    for name, polar in polars.items():
        if not polar.calm.is_calm:
            assert polar.calm.reasons, f"{name} was rejected with no reason given"


def test_no_flight_reports_a_polar_curve(polars):
    """Nothing in this logbook is a speed-run.

    Every flight here was flown at trim, so the airspeed spread within any
    one of them is whatever the wind correction produced across headings, not
    a deliberate change of speed. A slope fitted to that would be noise with
    a small standard error, and the module has to decline it on all 28 rather
    than on the ones that happen to look messy.
    """
    for name, polar in polars.items():
        assert polar.slope is None, (
            f"{name} reported a sink-vs-speed slope; no flight in this logbook "
            "contains a real speed sweep, so this is fitting scatter"
        )
        if polar.point is not None and polar.point.airspeed_kmh is not None:
            assert polar.slope_refused_because, name


def test_the_nominated_glide_qualifies(polars):
    """9 November, the flight the pilot put forward.

    Checked against their own account rather than against a frozen number:
    no climb anywhere, and one brief near-neutral moment they did not turn
    in. If the detector rejected the flight over that moment the threshold
    would be too tight; if it could not find the moment at all the vario
    handling would be wrong. Both are asserted.
    """
    polar = polars[NOMINATED]
    assert polar.calm.is_calm, polar.calm.reasons
    assert polar.calm.n_thermals == 0

    # The pilot remembers "about +0.14 m/s". Averaged over 30 s the detector
    # puts the best air in the flight at roughly +0.10, which is the same
    # moment seen through a longer window -- and comfortably under the
    # 0.30 m/s bar, so it does not disqualify the day.
    assert 0.0 < polar.calm.best_sustained_lift_ms < 0.2
    assert polar.calm.best_sustained_lift_ms < Config().polar_calm_max_sustained_lift_ms
    assert polar.calm.best_lift_at_utc is not None

    # Three of its ten turns go all the way round, which is what makes the
    # airspeed knowable on this flight at all.
    assert polar.wind is not None
    assert polar.wind.n_circles == 3
    # A full turn samples every heading, so the wind is constrained in both
    # axes rather than only across the mean track.
    assert polar.wind.conditioning < 12

    assert polar.point is not None
    assert polar.point.airspeed_kmh is not None
    assert polar.point.n_segments >= 3
    # One point, one trim setting. The speed spread is smaller than the wind
    # could have manufactured, so no curve.
    assert polar.speed_spread_kmh < polar.speed_spread_from_wind_kmh
    assert polar.slope is None


def test_the_nominated_glide_lands_on_a_plausible_paraglider_polar(polars):
    """Independent of any snapshot: bounds a low-B wing has to satisfy.

    A frozen number can freeze a wrong value. These are the limits outside
    which the result would be nonsense whatever was frozen -- a 1.3 m/s sink
    at 35 km/h is an ordinary trim-speed figure for a low-B, and a glide
    ratio of 7.4 through very slightly sinking air is what the measurement
    should look like.
    """
    point = polars[NOMINATED].point
    assert 28.0 < point.airspeed_kmh < 45.0, "implausible trim airspeed"
    assert -2.0 < point.sink_ms < -0.7, "implausible still-air sink"
    assert 5.0 < point.glide_ratio < 10.0, "implausible glide ratio"
    # Thinner air up there, so the sea-level equivalent of both axes is
    # slower and shallower while the ratio is untouched.
    assert point.airspeed_sea_level_kmh < point.airspeed_kmh
    assert point.sink_sea_level_ms > point.sink_ms
    # The weight is pilot-declared and has to be attached to the figure.
    assert point.at_weight_kg == Config().all_up_weight_kg


def test_the_airmass_error_is_measured_rather_than_assumed():
    """The number a single flight cannot produce.

    If the calm flights were all in genuinely still air they would all
    measure the same sink, because it is the same wing at the same weight.
    They do not, so the spread between them measures the vertical air motion
    that survives the calm test -- the error bar that actually matters, and
    the one that is several times the statistical error within any flight.
    """
    sinks = []
    for path in REAL_FLIGHTS:
        polar = analyze(path, Config()).polar
        if polar.calm.is_calm and polar.point is not None:
            sinks.append(polar.point.sink_ms)

    assert len(sinks) >= 2, "need two calm flights to have an airmass error at all"
    spread = max(sinks) - min(sinks)
    # Comfortably larger than the ~0.02-0.09 m/s statistical error inside a
    # single flight, which is the whole point: quoting the statistical error
    # alone would understate the uncertainty several-fold.
    assert spread > 0.1, (
        "the calm flights agree far better than their airmass should allow; "
        "check whether the gate has become so tight only one kind of day gets "
        "through"
    )
    # And not so wide that "calm" has stopped meaning anything.
    assert spread < 1.0, f"calm flights disagree by {spread:.2f} m/s on sink"


def test_a_flight_with_no_full_circle_gives_sink_but_no_airspeed():
    """The honest half-result, on a real flight rather than a synthetic one.

    11 November is the sledder the original spec hand-verified. It is calm,
    but none of its three turns goes all the way round, so there is nothing
    to measure the wind from. Sink does not care about wind and comes out
    fine; the airspeed is unknowable and has to be absent rather than
    quietly filled in with ground speed.
    """
    path = RAW_IGC / "nishant.20261111-121235.igc"
    if not path.exists():
        pytest.skip(f"{path} not present")
    polar = analyze(path, Config()).polar

    assert polar.calm.is_calm
    assert polar.wind is None
    assert polar.point is not None
    assert polar.point.sink_ms < 0
    assert polar.point.airspeed_kmh is None
    assert polar.point.glide_ratio is None
    assert any("half a polar point" in note for note in polar.notes)

"""Calm-air polar: the wing's own sink against its own airspeed.

Ozone publishes no polar for the Geo 6, and the rest of this package cannot
supply one. `metrics.baseline_sink_ms` is the median vario over straight
flight, which is the right number for the questions it answers but is not a
polar: a vario measures the wing's sink *plus* whatever the air is doing,
and a pilot spends their time hunting rising air, so averaged over a thermic
flight the figure is biased optimistic. Across the 28 flights here that bias
is visible directly -- baseline sink runs from -0.29 m/s on the boomiest day
to -1.31 m/s on the calmest, a 1.0 m/s spread that is the weather, not the
wing.

So a polar needs a flight where the air was doing nothing, and that is a
claim to be tested rather than accepted. Three things have to go right, and
this module keeps them separate because conflating any two of them is how a
plausible-looking wrong polar gets made.

**1. Was the air still?** `assess_airmass` answers that from the vario
distribution, not from the pilot's recollection. "I found no lift" means the
pilot found none; it does not establish that the air was vertically still.
The gates are on how *spread* the vario was (convection is lumpy), on the
best sustained lift anywhere in the flight, on whether any height was won
back, and on the thermal detector finding nothing. Note what this can and
cannot do: it rules out convective turbulence, because turbulence shows up
as variance. It cannot rule out a uniformly subsiding or rising airmass,
because a uniform vertical motion adds a constant to every sample and
changes no spread statistic at all. That residual is bounded empirically
instead -- see the cross-flight scatter in `pool_polar`.

**2. What was the airspeed?** A polar is sink against *airspeed*, and the
log records ground speed. On a single straight glide the two cannot be
separated: any airspeed plus the matching along-track wind reproduces the
same ground track. What breaks the degeneracy is flying several headings in
the same air. Over a full circle the ground-velocity vector traces a circle
of radius equal to the airspeed, centred on the wind vector, so fitting a
circle to the per-fix ground velocities through one complete turn recovers
both at once -- with good conditioning, because a full turn samples every
heading. That is `wind_from_turn_circles`.

This is deliberately *not* in `wind.py`. That module measures wind from the
drift of successive circle *centres* in space, needs two full circles in one
turn run, and explicitly threw away its fitted-airspeed byproduct as
uninformative. Here the airspeed is the point, one circle is enough, and the
estimate has to come from the same seconds the glide did. Two estimators
with different requirements answering different questions; merging them
would make both harder to read.

**3. Which seconds are on the polar?** Only straight, steady ones.
`find_glide_segments` gates on that. A banked wing carries a load factor of
roughly 1/cos(bank): it flies faster and sinks faster, so a turn does not
sit on the straight-flight polar at all. The turns here are used for the
wind fit and for nothing else, and the straight segments are used for sink
and for nothing else. The two uses never mix.

**What comes out.** One straight glide at one trim setting is one point, not
a curve. `compute_polar` returns the segments it found and a single
duration-weighted point, and offers a slope only when the airspeed actually
varied by more than the wind estimate could have invented -- the test is
`speed_spread > 2 * |wind|`, because swinging the heading through 180
degrees in a wind of |w| moves the along-track component by 2|w| and so
manufactures exactly that much apparent airspeed range out of nothing. On
the 9 November flight the observed spread is 7.3 km/h against a 2|w| of 12.9,
so no slope is reported, and that refusal is the correct answer rather than
a limitation.

**Weight.** Sink scales as the square root of wing loading, so a point
measured at one all-up weight transfers to another by
`sink * sqrt(W_new / W_measured)`. The wing area cancels out of that ratio,
which is why re-weighting works here even though the Geo 6 size (and so its
area) is not recorded in the log -- the header says only "Ozone/Geo 6". The
weight itself is *declared by the pilot*, not measured from anything in the
file, so it travels attached to every figure: a sink rate without the weight
it was flown at is meaningless.

**Density.** Both speed and sink scale as sqrt(1/rho), so the glide ratio is
density-independent but the two axes are not. The figures are reported twice:
as flown at the segment's own altitude, and reduced to sea-level equivalent
so a future test flown from a different height is comparable.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import sqlite3

import numpy as np

from .config import Config
from .geo import local_xy
from .metrics import fmt_utc
from .parser import FixSeries
from .segments import Segments
from .series import DerivedSeries

# ISA density ratio exponent and lapse coefficient, from the standard
# atmosphere. Used only to put speed and sink on a common datum; at the
# ~1150 m these flights average it is a 6% correction, which is smaller than
# the measurement uncertainty but larger than the rounding, so it is applied
# rather than ignored.
_ISA_LAPSE_PER_M = 2.25577e-5
_ISA_DENSITY_EXPONENT = 4.25588


def density_ratio(altitude_m: float) -> float:
    """Air density at `altitude_m` as a fraction of sea level, ISA."""
    base = max(1.0 - _ISA_LAPSE_PER_M * altitude_m, 1e-6)
    return float(base**_ISA_DENSITY_EXPONENT)


def sea_level_factor(altitude_m: float) -> float:
    """Divide a true airspeed or sink measured at `altitude_m` by this to get
    the sea-level-equivalent value.

    Both axes carry the same sqrt(1/rho), so a glide ratio is unaffected and
    only the two speeds move.
    """
    return float(np.sqrt(1.0 / density_ratio(altitude_m)))


def sink_at_weight(sink_ms: float, measured_kg: float, target_kg: float) -> float:
    """Re-weight a sink rate from one all-up weight to another.

    Sink goes as sqrt(wing loading) and the wing area is the same wing in
    both terms, so it cancels: only the weight ratio is needed. This is why
    not knowing the Geo 6's size does not block re-weighting.
    """
    if measured_kg <= 0 or target_kg <= 0:
        return float("nan")
    return float(sink_ms * np.sqrt(target_kg / measured_kg))


@dataclass
class AirmassCalm:
    """Whether the air was still enough for the wing's sink to be measurable.

    Every figure here is evidence, kept alongside the verdict so a reader can
    disagree with the thresholds rather than having to trust them.
    """

    is_calm: bool
    # Spread of the vario distribution. The headline discriminator: thermic
    # days here run 0.9-1.6 m/s, the four calm ones 0.43-0.74.
    vario_iqr_ms: float
    # Best lift found anywhere in the flight, averaged over a window long
    # enough that it could have been a climb rather than a bump.
    best_sustained_lift_ms: float
    best_lift_at_utc: str | None
    best_lift_window_s: float
    # Share of airborne time above the lift threshold, duration-weighted.
    climb_time_share_pct: float
    # Height climbed back as a share of height lost. A calm sledder is ~1%.
    height_regain_pct: float
    n_thermals: int
    # Empty when calm; otherwise what disqualified the flight, in the
    # pilot's terms rather than as threshold names.
    reasons: list[str] = field(default_factory=list)


@dataclass
class GlideWind:
    """Wind and turn airspeed from fitting a circle to the ground-velocity
    vectors through each complete turn.

    `conditioning` is the condition number of the fit's design matrix,
    averaged over circles. It is reported because a residual alone cannot
    detect the failure mode that matters: headings clustered in a narrow arc
    fit a circle beautifully while leaving the centre almost free to slide
    along one axis. A full turn gives roughly 7-10; a 170-degree arc gives
    13-20 and should not be trusted.
    """

    speed_kmh: float
    from_deg: float
    n_circles: int
    # Standard error on the wind vector magnitude, from the scatter of the
    # per-circle centres. This is what sets the airspeed uncertainty.
    speed_stderr_kmh: float
    conditioning: float
    residual_ms: float
    # Turn airspeed. Not a polar point -- a banked wing is loaded by
    # 1/cos(bank) and flies off the straight-flight curve -- but worth
    # reporting as a sanity check against the straight-glide airspeed.
    turn_airspeed_kmh: float


@dataclass
class GlideSegment:
    """One straight, steady stretch of glide: a candidate polar observation.

    `sink_ms` is the least-squares slope of altitude against time over the
    segment, not the mean of the smoothed vario. The slope uses every fix
    once, comes with an honest standard error, and is immune to the vario
    smoothing windows reaching outside the segment.
    """

    start_utc: str
    start_idx: int
    end_idx: int
    duration_s: float
    heading_deg: float
    mean_alt_m: float
    ground_speed_kmh: float
    # None when no complete turn was available to measure the wind from. The
    # sink is still good; the airspeed simply is not known.
    airspeed_kmh: float | None
    sink_ms: float
    sink_stderr_ms: float
    # Glide ratio through the air, available only with an airspeed.
    glide_ratio: float | None
    # How far the altitude trace departed from a straight line, RMS. The
    # steadiness gate: 1 m of this is the altimeter's own quantisation, so
    # anything well above that is air doing something.
    alt_residual_m: float


@dataclass
class PolarPoint:
    """The one defensible result of a calm glide: sink at a speed, at a
    weight, with uncertainties.

    Deliberately singular. A straight glide at one trim setting measures one
    point; interpolating a curve through it would be inventing the shape.
    """

    airspeed_kmh: float | None
    airspeed_stderr_kmh: float | None
    sink_ms: float
    # Statistical error from the segments alone. It does NOT include the
    # airmass systematic, which is the larger term -- see
    # `airmass_systematic_ms` on the pooled result.
    sink_stderr_ms: float
    glide_ratio: float | None
    n_segments: int
    total_duration_s: float
    mean_alt_m: float
    # The same two figures reduced to sea level, so a test flown from a
    # different launch height is comparable.
    airspeed_sea_level_kmh: float | None
    sink_sea_level_ms: float
    # Pilot-declared, never measured from the log. Carried on the point so a
    # number taken at one load cannot be silently read at another.
    at_weight_kg: float


@dataclass
class PolarSlope:
    """How sink changes with airspeed, when the data can support the question.

    Mostly this is None and `refused_because` says why. A real paraglider
    polar changes sink by roughly 0.02-0.05 m/s per km/h in the trim region;
    a fit that comes back an order of magnitude steeper than that is fitting
    noise, however small its standard error looks.
    """

    d_sink_per_kmh: float
    stderr_per_kmh: float
    speed_spread_kmh: float
    n_segments: int


@dataclass
class FlightPolar:
    """What one flight can contribute to a polar."""

    calm: AirmassCalm
    wind: GlideWind | None
    segments: list[GlideSegment]
    point: PolarPoint | None
    slope: PolarSlope | None
    # Why no slope was fitted. Present whenever `slope` is None and there
    # were segments to try, because "we declined to fit this" is a result.
    slope_refused_because: str | None
    # Observed airspeed range across segments, and the range that the wind
    # estimate alone could have manufactured (2 * |wind|). The first has to
    # beat the second before any speed structure is believable.
    speed_spread_kmh: float
    speed_spread_from_wind_kmh: float
    at_weight_kg: float
    # Wing loading, when the pilot has supplied an area. The Geo 6 ships in
    # several sizes and the IGC header records none, so this is normally
    # None and the weight travels on its own -- which is all the
    # re-weighting formula needs.
    wing_loading_kg_m2: float | None
    notes: list[str] = field(default_factory=list)


def _rolling_time_mean(t_s: np.ndarray, values: np.ndarray, window_s: float) -> np.ndarray:
    """Mean of `values` over a centred window of `window_s` seconds.

    By time, not by sample count: the fix interval is not reliably 1 Hz, so a
    fixed-width index window would cover different durations in different
    parts of the same flight.
    """
    lo = np.searchsorted(t_s, t_s - window_s / 2.0, side="left")
    hi = np.searchsorted(t_s, t_s + window_s / 2.0, side="right")
    cumulative = np.concatenate(([0.0], np.cumsum(values)))
    return (cumulative[hi] - cumulative[lo]) / np.maximum(hi - lo, 1)


def assess_airmass(
    fixes: FixSeries,
    series: DerivedSeries,
    segments: Segments,
    config: Config,
) -> AirmassCalm:
    """Decide whether this flight's air was still, from the vario alone.

    Four independent gates, because each catches a different way of being
    wrong about a day:

    - **Spread.** Convection is lumpy. The interquartile range of the vario
      measures that lumpiness without caring what the mean was, so it is not
      fooled by a flight that happened to average out.
    - **Best lift.** A day with one good climb in it is not calm, even if the
      pilot declined the climb. Averaged over a window long enough to have
      been workable, nothing anywhere may exceed the lift threshold.
    - **Height won back.** The cheapest sanity check there is, and the one
      closest to what the pilot actually experienced.
    - **Thermals.** The existing detector is conservative, so anything it
      finds is real.

    What no statistic here can test is a uniformly rising or sinking airmass:
    it shifts every sample equally and leaves every spread untouched. That
    limit is handled by comparing independent calm flights, not by a gate.
    """
    t = fixes.t_s.astype(float)
    vario = series.vario_ms
    dt = series.dt_s.copy()
    dt[0] = 0.0
    total_dt = float(np.sum(dt)) or 1.0

    q25, q75 = (float(v) for v in np.percentile(vario, [25, 75]))
    iqr = q75 - q25

    window = config.polar_calm_lift_window_s
    rolled = _rolling_time_mean(t, vario, window)
    best_idx = int(np.argmax(rolled))
    best_lift = float(rolled[best_idx])

    climb_share = 100.0 * float(
        np.sum(dt[vario > config.lift_segment_vario_threshold_ms])
    ) / total_dt
    height_lost = float(fixes.pressure_alt_m[0] - fixes.pressure_alt_m[-1])
    alt_steps = np.diff(series.alt_smooth_m)
    climbed = float(np.sum(alt_steps[alt_steps > 0]))
    regain = 100.0 * climbed / max(height_lost, 1.0)

    reasons: list[str] = []
    if iqr > config.polar_calm_max_vario_iqr_ms:
        reasons.append(
            f"the vario was too spread out ({iqr:.2f} m/s between the quartiles, "
            f"bar is {config.polar_calm_max_vario_iqr_ms:.2f}) -- that scatter is "
            "convection, and it swamps the wing's own sink"
        )
    if best_lift > config.polar_calm_max_sustained_lift_ms:
        reasons.append(
            f"there was real lift in the air ({best_lift:+.2f} m/s averaged over "
            f"{window:.0f} s at {fmt_utc(t[best_idx])}), whether or not it was worked"
        )
    if regain > config.polar_calm_max_height_regain_pct:
        reasons.append(
            f"{regain:.0f}% of the height lost was won back again, so the air was "
            "lifting somewhere"
        )
    if segments.thermals:
        reasons.append(
            f"{len(segments.thermals)} thermal(s) were detected on this flight"
        )

    return AirmassCalm(
        is_calm=not reasons,
        vario_iqr_ms=iqr,
        best_sustained_lift_ms=best_lift,
        best_lift_at_utc=fmt_utc(t[best_idx]),
        best_lift_window_s=window,
        climb_time_share_pct=climb_share,
        height_regain_pct=regain,
        n_thermals=len(segments.thermals),
        reasons=reasons,
    )


def _ground_velocity(fixes: FixSeries) -> tuple[np.ndarray, np.ndarray]:
    """Per-fix ground velocity as local east/north components, m/s.

    Centred differences, matching the convention in `wind._grid_search_wind`,
    with the two end samples carried inward rather than left at zero -- a
    zero velocity at an endpoint would sit at the centre of the velocity
    circle and drag the wind estimate toward it.
    """
    t = fixes.t_s.astype(float)
    x, y = local_xy(fixes.lat, fixes.lon, float(np.mean(fixes.lat)), float(np.mean(fixes.lon)))
    n = len(t)
    vx = np.zeros(n)
    vy = np.zeros(n)
    if n < 3:
        return vx, vy
    span = np.maximum(t[2:] - t[:-2], 1.0)
    vx[1:-1] = (x[2:] - x[:-2]) / span
    vy[1:-1] = (y[2:] - y[:-2]) / span
    vx[0], vy[0] = vx[1], vy[1]
    vx[-1], vy[-1] = vx[-2], vy[-2]
    return vx, vy


def _fit_velocity_circle(
    vx: np.ndarray, vy: np.ndarray
) -> tuple[float, float, float, float, float]:
    """Fit a circle to a set of ground-velocity vectors.

    Ground velocity is air velocity plus wind. Through a complete turn at
    constant airspeed the air-velocity vector sweeps a circle of radius equal
    to the airspeed, so the ground-velocity scatter is that same circle
    translated by the wind. Centre is therefore the wind and radius the
    airspeed.

    Solved algebraically (the Kasa form: the circle equation rearranged into
    a linear system in cx, cy and r^2 - cx^2 - cy^2) rather than by iteration.
    That is exact in one step and has no starting guess to get wrong, and its
    known weakness -- bias when the points cover only a short arc -- is
    exactly the case the returned condition number is there to expose.

    Returns (cx, cy, radius, rms residual, condition number).
    """
    design = np.column_stack([vx, vy, np.ones_like(vx)])
    target = vx**2 + vy**2
    solution, *_ = np.linalg.lstsq(design, target, rcond=None)
    cx, cy = solution[0] / 2.0, solution[1] / 2.0
    radius = float(np.sqrt(max(solution[2] + cx**2 + cy**2, 0.0)))
    residual = np.hypot(vx - cx, vy - cy) - radius
    singular = np.linalg.svd(design, compute_uv=False)
    conditioning = float(singular[0] / singular[-1]) if singular[-1] > 0 else float("inf")
    return float(cx), float(cy), radius, float(np.sqrt(np.mean(residual**2))), conditioning


def wind_from_turn_circles(
    fixes: FixSeries, series: DerivedSeries, segments: Segments, config: Config
) -> GlideWind | None:
    """Wind and turn airspeed, from every turn that covers a whole circle.

    Only complete turns are used. A partial arc still fits a circle, but the
    centre is free to slide along the arc's own axis, so the wind component
    in that direction is essentially unconstrained while the residual stays
    small -- a confident-looking answer that is wrong in one direction. On the
    9 November flight the three full circles give condition numbers of 7-8
    and agree on the wind to within 2.3 km/h; its seven partial turns give
    13-19 and scatter from 2.7 to 11.8 km/h. That gap is the whole argument
    for the gate.

    Returns None when no turn goes all the way round, which is the honest
    outcome: without it the airspeed on this flight is not knowable, only the
    sink is.
    """
    full = [
        turn
        for turn in segments.turns
        if abs(turn.degrees_turned) >= config.polar_circle_min_deg
    ]
    if not full:
        return None

    vx, vy = _ground_velocity(fixes)
    centres: list[tuple[float, float]] = []
    radii: list[float] = []
    residuals: list[float] = []
    conditionings: list[float] = []
    for turn in full:
        window = slice(turn.start_idx, turn.end_idx + 1)
        cx, cy, radius, rms, conditioning = _fit_velocity_circle(vx[window], vy[window])
        centres.append((cx, cy))
        radii.append(radius)
        residuals.append(rms)
        conditionings.append(conditioning)

    wx = float(np.mean([c[0] for c in centres]))
    wy = float(np.mean([c[1] for c in centres]))
    speed = float(np.hypot(wx, wy))

    # Uncertainty from how far the independent circles disagree, which folds
    # in everything the per-circle residual cannot see: the airspeed drifting
    # between turns, the wind not actually being steady, the pilot's bank
    # changing. With one circle there is no disagreement to measure, so fall
    # back on that circle's own residual -- a floor, and flagged as such by
    # n_circles == 1.
    if len(centres) >= 2:
        spread = np.std([np.hypot(*c) for c in centres], ddof=1)
        stderr = float(spread / np.sqrt(len(centres)))
    else:
        stderr = float(residuals[0])

    return GlideWind(
        speed_kmh=speed * 3.6,
        from_deg=float((np.degrees(np.arctan2(-wx, -wy)) + 360) % 360),
        n_circles=len(centres),
        speed_stderr_kmh=stderr * 3.6,
        conditioning=float(np.mean(conditionings)),
        residual_ms=float(np.mean(residuals)),
        turn_airspeed_kmh=float(np.mean(radii)) * 3.6,
    )


def _straight_runs(
    t_s: np.ndarray, turn_rate: np.ndarray, config: Config
) -> list[tuple[int, int]]:
    """Contiguous stretches below the turning threshold, long enough to use.

    Reuses `turn_rate_threshold_deg_s` rather than introducing a polar-
    specific one: this is the same straight-versus-turning question the rest
    of the package asks, and a second threshold for it would be a second
    place for the answer to drift.
    """
    straight = np.abs(turn_rate) < config.turn_rate_threshold_deg_s
    padded = np.concatenate(([False], straight, [False]))
    edges = np.diff(padded.astype(np.int8))
    runs = zip(np.flatnonzero(edges == 1).tolist(), (np.flatnonzero(edges == -1) - 1).tolist())
    return [
        (a, b) for a, b in runs if float(t_s[b] - t_s[a]) >= config.polar_glide_min_duration_s
    ]


def find_glide_segments(
    fixes: FixSeries,
    series: DerivedSeries,
    segments: Segments,
    config: Config,
    wind: GlideWind | None,
) -> list[GlideSegment]:
    """Straight, steady glide stretches, with sink fitted by least squares.

    Three gates beyond being straight and long enough:

    - **The descent follows a straight line.** The RMS departure of altitude
      from its own least-squares fit has a floor set by the recorder: these
      logs quantise altitude to 1 m, which alone contributes about 0.3 m, and
      the observed floor on calm segments is 0.55-0.67 m. Well above that and
      the air is doing something on the segment's own timescale, so the
      fitted slope is not a steady-state sink.
    - **The speed is not changing.** A wing accelerating or decelerating is
      trading height for speed or the reverse, and its instantaneous sink is
      not on the polar at any speed.
    - **It is not climbing.** A segment with a positive slope is in lift,
      full stop, whatever the flight-level calm verdict said.

    These stay in force even on a flight that passed `assess_airmass`,
    because a calm flight can still contain one lifty patch -- on 9 November
    it does -- and the point of the gates is to keep that patch off the polar
    rather than to re-litigate the day.
    """
    t = fixes.t_s.astype(float)
    alt = fixes.pressure_alt_m.astype(float)
    vx, vy = _ground_velocity(fixes)
    if wind is not None:
        toward = np.radians(wind.from_deg + 180.0)
        wx = wind.speed_kmh / 3.6 * np.sin(toward)
        wy = wind.speed_kmh / 3.6 * np.cos(toward)
    else:
        wx = wy = None

    found: list[GlideSegment] = []
    for a, b in _straight_runs(t, series.turn_rate_deg_s, config):
        window = slice(a, b + 1)
        times, heights = t[window], alt[window]
        centred = times - times.mean()
        design = np.column_stack([centred, np.ones_like(centred)])
        coefficients, *_ = np.linalg.lstsq(design, heights, rcond=None)
        sink = float(coefficients[0])
        residual = heights - design @ coefficients
        rms = float(np.sqrt(np.mean(residual**2)))
        if rms > config.polar_glide_max_alt_residual_m:
            continue
        if sink >= 0:
            continue

        ground = np.hypot(vx[window], vy[window])
        if float(np.std(ground) * 3.6) > config.polar_glide_max_speed_sd_kmh:
            continue

        # Standard error of a least-squares slope: residual variance over the
        # spread of the x values. With ~20-40 one-second fixes this lands
        # around 0.01-0.04 m/s, which is why the airmass term below, not this
        # one, is what bounds the answer.
        dof = max(len(times) - 2, 1)
        stderr = float(
            np.sqrt((residual @ residual / dof) / np.sum(centred**2))
        )

        airspeed = (
            float(np.hypot(vx[window] - wx, vy[window] - wy).mean())
            if wx is not None
            else None
        )
        found.append(
            GlideSegment(
                start_utc=fmt_utc(times[0]),
                start_idx=a,
                end_idx=b,
                duration_s=float(times[-1] - times[0]),
                heading_deg=float(
                    np.degrees(np.arctan2(vx[window].mean(), vy[window].mean())) % 360
                ),
                mean_alt_m=float(heights.mean()),
                ground_speed_kmh=float(ground.mean() * 3.6),
                airspeed_kmh=None if airspeed is None else airspeed * 3.6,
                sink_ms=sink,
                sink_stderr_ms=stderr,
                glide_ratio=None if airspeed is None else airspeed / abs(sink),
                alt_residual_m=rms,
            )
        )
    return found


# A real paraglider polar changes sink by roughly 0.02-0.05 m/s per km/h
# through the trim region. A fit steeper than this is not a steep polar, it
# is noise with a small standard error, and saying so out loud is cheaper
# than hoping nobody plots it.
_IMPLAUSIBLE_SLOPE_MS_PER_KMH = 0.15


def _fit_slope(points: list[GlideSegment]) -> tuple[PolarSlope | None, str | None]:
    """Weighted least-squares slope of sink against airspeed, or a refusal."""
    usable = [p for p in points if p.airspeed_kmh is not None]
    if len(usable) < 4:
        return None, (
            f"only {len(usable)} straight segment(s) with a known airspeed -- a "
            "slope needs at least four, and even then the speeds have to differ "
            "for a reason other than the wind"
        )
    speeds = np.array([p.airspeed_kmh for p in usable], dtype=float)
    sinks = np.array([p.sink_ms for p in usable], dtype=float)
    weights = np.array([p.duration_s for p in usable], dtype=float)

    design = np.column_stack(
        [speeds - np.average(speeds, weights=weights), np.ones_like(speeds)]
    )
    weighted = design.T * weights
    normal = weighted @ design
    coefficients = np.linalg.solve(normal, weighted @ sinks)
    residual = sinks - design @ coefficients
    dof = max(len(speeds) - 2, 1)
    covariance = np.linalg.inv(normal) * float(residual @ (weights * residual) / dof)
    slope = float(coefficients[0])
    stderr = float(np.sqrt(covariance[0, 0]))

    if abs(slope) > _IMPLAUSIBLE_SLOPE_MS_PER_KMH:
        return None, (
            f"the fitted slope ({slope:+.2f} m/s per km/h) is far steeper than any "
            "real polar, which means it is fitting scatter rather than the wing"
        )
    return (
        PolarSlope(
            d_sink_per_kmh=slope,
            stderr_per_kmh=stderr,
            speed_spread_kmh=float(speeds.max() - speeds.min()),
            n_segments=len(usable),
        ),
        None,
    )


def compute_polar(
    fixes: FixSeries,
    series: DerivedSeries,
    segments: Segments,
    config: Config,
) -> FlightPolar:
    """Everything one flight can say about the wing's polar."""
    calm = assess_airmass(fixes, series, segments, config)
    wind = wind_from_turn_circles(fixes, series, segments, config)
    weight = config.all_up_weight_kg
    loading = (
        weight / config.wing_area_m2
        if config.wing_area_m2 and config.wing_area_m2 > 0
        else None
    )

    notes: list[str] = []
    if not calm.is_calm:
        # Nothing further is computed on a thermic flight. The segments would
        # look perfectly well-formed -- straight, steady, a clean sink slope
        # -- and would be measuring the air, which is exactly the mistake
        # this module exists to prevent.
        return FlightPolar(
            calm=calm,
            wind=wind,
            segments=[],
            point=None,
            slope=None,
            slope_refused_because=None,
            speed_spread_kmh=float("nan"),
            speed_spread_from_wind_kmh=float("nan"),
            at_weight_kg=weight,
            wing_loading_kg_m2=loading,
            notes=["The air was not still on this flight, so none of it is on the polar."],
        )

    found = find_glide_segments(fixes, series, segments, config, wind)
    if wind is None:
        notes.append(
            "No turn on this flight went all the way round, so there is nothing to "
            "measure the wind from and the airspeed is unknown. The sink is still "
            "good -- sink does not care about wind -- so this flight gives half a "
            "polar point: a rate without a speed to put it at."
        )
    if not found:
        return FlightPolar(
            calm=calm,
            wind=wind,
            segments=[],
            point=None,
            slope=None,
            slope_refused_because=None,
            speed_spread_kmh=float("nan"),
            speed_spread_from_wind_kmh=float("nan"),
            at_weight_kg=weight,
            wing_loading_kg_m2=loading,
            notes=notes
            + [
                "The air was still, but no stretch of flight was straight and steady "
                f"for {config.polar_glide_min_duration_s:.0f} s, so there is nothing "
                "to measure sink over."
            ],
        )

    durations = np.array([s.duration_s for s in found], dtype=float)
    sinks = np.array([s.sink_ms for s in found], dtype=float)
    altitudes = np.array([s.mean_alt_m for s in found], dtype=float)
    mean_sink = float(np.average(sinks, weights=durations))
    mean_alt = float(np.average(altitudes, weights=durations))

    # Two error terms, and the larger one wins. Each segment's own slope is
    # known to ~0.02 m/s, but the segments disagree with each other by more
    # than that, so the scatter between them is the honest figure: it
    # contains whatever the air was still doing on the segment timescale.
    if len(found) > 1:
        between = float(np.std(sinks, ddof=1) / np.sqrt(len(sinks)))
    else:
        between = 0.0
    sink_err = max(between, float(np.sqrt(np.sum(durations**2 * np.array(
        [s.sink_stderr_ms for s in found]) ** 2)) / durations.sum()))

    with_airspeed = [s for s in found if s.airspeed_kmh is not None]
    if with_airspeed:
        speeds = np.array([s.airspeed_kmh for s in with_airspeed], dtype=float)
        speed_weights = np.array([s.duration_s for s in with_airspeed], dtype=float)
        mean_speed = float(np.average(speeds, weights=speed_weights))
        spread = float(speeds.max() - speeds.min())
        # Error on the mean airspeed is dominated by the wind estimate, not
        # by the scatter: a wrong wind shifts every segment the same way, so
        # averaging more segments does not help.
        speed_err = float(
            np.hypot(wind.speed_stderr_kmh if wind else 0.0, np.std(speeds) / np.sqrt(len(speeds)))
        )
    else:
        mean_speed = speed_err = None
        spread = float("nan")

    manufacturable = 2.0 * wind.speed_kmh if wind else float("nan")
    slope, refusal = (None, None)
    if with_airspeed:
        if np.isfinite(spread) and spread <= manufacturable:
            refusal = (
                f"the airspeeds only spread {spread:.1f} km/h, and a wind of "
                f"{wind.speed_kmh:.1f} km/h can manufacture {manufacturable:.1f} km/h "
                "of apparent spread on its own by heading change alone. There is no "
                "speed structure here to fit -- this is one point at one trim setting"
            )
        else:
            slope, refusal = _fit_slope(with_airspeed)

    factor = sea_level_factor(mean_alt)
    point = PolarPoint(
        airspeed_kmh=mean_speed,
        airspeed_stderr_kmh=speed_err,
        sink_ms=mean_sink,
        sink_stderr_ms=sink_err,
        glide_ratio=(mean_speed / 3.6 / abs(mean_sink)) if mean_speed else None,
        n_segments=len(found),
        total_duration_s=float(durations.sum()),
        mean_alt_m=mean_alt,
        airspeed_sea_level_kmh=(mean_speed / factor) if mean_speed else None,
        sink_sea_level_ms=mean_sink / factor,
        at_weight_kg=weight,
    )

    return FlightPolar(
        calm=calm,
        wind=wind,
        segments=found,
        point=point,
        slope=slope,
        slope_refused_because=refusal,
        speed_spread_kmh=spread,
        speed_spread_from_wind_kmh=manufacturable,
        at_weight_kg=weight,
        wing_loading_kg_m2=loading,
        notes=notes,
    )


# --- pooling across the logbook -------------------------------------------


@dataclass
class PolarFlight:
    """One flight's contribution, with enough identity to look it up."""

    flight_id: int
    source_file: str
    flight_date: str | None
    launch_time_local: str | None
    airtime_s: float
    is_calm: bool
    vario_iqr_ms: float
    best_sustained_lift_ms: float
    n_thermals: int
    reasons: list[str]
    point: PolarPoint | None
    wind_kmh: float | None
    n_circles: int
    n_segments: int


@dataclass
class PooledPolar:
    """The logbook's whole answer to "what is this wing's polar".

    `airmass_systematic_ms` is the number that matters most and the one a
    single flight cannot produce. If every calm flight were truly in still
    air they would all measure the same sink, so the scatter between them is
    a direct measurement of how much vertical air motion survives the calm
    test. It is the dominant error bar on every point here, several times the
    statistical error within any one flight.
    """

    flights: list[PolarFlight]
    n_flights: int
    n_calm: int
    points: list[PolarPoint]
    # Best single estimate: the calm flight with the *least lift in the air*
    # that also measured an airspeed. Chosen on the quality of the evidence,
    # never on the value of the answer -- picking the flight that read the
    # most sink would be choosing the result first, and it rewards whichever
    # flight happened to be noisiest downward.
    best_point: PolarPoint | None
    best_point_file: str | None
    # Range of sink across every calm flight, which is the spread a reader
    # should actually look at before believing any single number.
    sink_range_ms: tuple[float, float] | None
    airmass_systematic_ms: float | None
    at_weight_kg: float
    wing_loading_kg_m2: float | None
    # What a flight would have to look like to produce a point, for when
    # there are none.
    required: str
    warnings: list[str] = field(default_factory=list)


_REQUIRED = (
    "A polar point needs a deliberate smooth-air glide: launch high, fly "
    "straight and hands-up for at least 30 seconds at a time without "
    "searching for lift, and do it when the air is dead -- early morning or "
    "the last glass-off hour. Fly one complete 360 somewhere in it: a full "
    "circle is what lets the wind be measured, and without the wind the log "
    "gives sink but no airspeed to plot it against. For a curve rather than "
    "a single point, repeat the straight legs at distinctly different speed-"
    "bar settings, holding each one steady, and fly each leg on two opposite "
    "headings so the wind cannot be mistaken for a speed change."
)


def pool_polar(conn: sqlite3.Connection, config: Config | None = None) -> PooledPolar:
    """Run the detector over every stored flight.

    Deliberately over *every* flight, not only the ones expected to qualify.
    A detector that finds calm air on a boomy day is broken, and the only way
    to know it is not is to point it at days that were definitely not calm
    and watch it say so. Those rejections are the test, so they are carried
    in the result rather than filtered out of it -- the view shows them.

    Flights are re-analysed from their IGC files rather than read back from
    the stored `analysis_json`, matching what `/flights/{id}/series` does and
    for the same reason: the result then reflects the current analysis code
    instead of whatever ran at import, so a change to a threshold here shows
    up without a re-import. The caller is expected to hold the result.
    """
    # Imported here rather than at module scope. `analysis` imports this
    # module to compute each flight's polar, and `store` imports `analysis`,
    # so either at the top would be an import cycle. Everything above this
    # function works on one already-parsed flight and needs neither; pooling
    # is the only part that reaches for the pipeline and the database.
    from . import store
    from .analysis import analyze

    config = config or Config()
    flights: list[PolarFlight] = []
    missing = 0

    for record in store.list_flights(conn):
        full = store.get_flight(conn, record["id"])
        if full is None:
            continue
        source = store.resolve_source(full)
        if source is None:
            missing += 1
            continue
        try:
            analysis = analyze(source, config)
        except (OSError, ValueError):
            missing += 1
            continue
        polar = analysis.polar
        flights.append(
            PolarFlight(
                flight_id=record["id"],
                source_file=record["source_file"],
                flight_date=record.get("flight_date"),
                launch_time_local=analysis.metrics.launch_time_local,
                airtime_s=analysis.metrics.airtime_s,
                is_calm=polar.calm.is_calm,
                vario_iqr_ms=polar.calm.vario_iqr_ms,
                best_sustained_lift_ms=polar.calm.best_sustained_lift_ms,
                n_thermals=polar.calm.n_thermals,
                reasons=polar.calm.reasons,
                point=polar.point,
                wind_kmh=polar.wind.speed_kmh if polar.wind else None,
                n_circles=polar.wind.n_circles if polar.wind else 0,
                n_segments=len(polar.segments),
            )
        )

    calm = [f for f in flights if f.is_calm]
    points = [f.point for f in calm if f.point is not None]

    # Pick the headline flight on the evidence, not on the answer. The
    # tempting rule is "take the most sink", on the argument that any lift
    # left in a calm flight flatters the wing and the site's residual air
    # motion is more often up than down (the pooled median air-relative lift
    # across this logbook is +0.17 m/s). That argument is sound as a
    # statement about *direction of bias* and is reported as one below, but
    # it is a bad selection rule: it picks whichever flight was noisiest
    # downward and calls the noise a measurement. On this logbook the two
    # rules disagree, and the quiet flight has a third of the scatter.
    #
    # So: least lift in the air, among flights that also got an airspeed. A
    # sink rate with no speed to plot it at is not a polar point.
    best_file: str | None = None
    best_point: PolarPoint | None = None
    best_iqr = float("inf")
    for flight in calm:
        if flight.point is None or flight.point.airspeed_kmh is None:
            continue
        if flight.vario_iqr_ms < best_iqr:
            best_point, best_file = flight.point, flight.source_file
            best_iqr = flight.vario_iqr_ms

    sinks = [p.sink_ms for p in points]
    systematic = float(np.std(sinks, ddof=1)) if len(sinks) > 1 else None
    sink_range = (min(sinks), max(sinks)) if sinks else None

    warnings: list[str] = []
    if missing:
        warnings.append(
            f"{missing} flight(s) could not be re-read from their IGC file and are "
            "not included."
        )
    if len(points) == 1:
        warnings.append(
            "Only one calm flight has produced a point, so there is nothing to "
            "measure the airmass error against. The uncertainty shown is the "
            "statistical one, which is the smaller term."
        )
    if points:
        warnings.append(
            "The calm test rules out convection, which is lumpy and shows up as "
            "scatter. It cannot rule out air that was rising or sinking evenly "
            "everywhere, because that shifts every reading by the same amount and "
            "changes no spread at all. The bias is not symmetric either: weak "
            "general lift is ordinary and a whole flight inside a uniform "
            "downdraught is not, so if these numbers are wrong the wing most "
            "likely sinks a little faster than they say, not slower."
        )
    if points:
        warnings.append(
            f"Every sink rate here was measured at {config.all_up_weight_kg:.0f} kg "
            "all-up, which you told us rather than something the log knows. At "
            "another weight W, multiply by sqrt(W / "
            f"{config.all_up_weight_kg:.0f})."
        )

    return PooledPolar(
        flights=flights,
        n_flights=len(flights),
        n_calm=len(calm),
        points=points,
        best_point=best_point,
        best_point_file=best_file,
        sink_range_ms=sink_range,
        airmass_systematic_ms=systematic,
        at_weight_kg=config.all_up_weight_kg,
        wing_loading_kg_m2=(
            config.all_up_weight_kg / config.wing_area_m2
            if config.wing_area_m2 and config.wing_area_m2 > 0
            else None
        ),
        required=_REQUIRED,
        warnings=warnings,
    )

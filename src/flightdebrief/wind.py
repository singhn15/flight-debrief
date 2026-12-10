"""Wind estimation from circling, by three methods that check each other.

While circling, the pilot and the thermal drift downwind together, so the
movement of the circle's centre *is* the wind. Everything here measures
that movement; the three methods differ in how much track they need.

1. **Per-circle least-squares fit** -- the headline figure. Over one
   circle the track is a circle of unknown centre and radius translated at
   a constant drift velocity, so centre, radius, drift and rotation rate
   are fitted to the fixes directly. Needs ONE circle, and the fit's
   covariance gives a real standard error on the drift rather than a
   bucket.
2. **Successive circle centroids** -- kept unchanged as an independent
   cross-check. Needs TWO full circles in one turn run, so it is silent on
   8 of the 28 flights here, but it shares no algebra with the fit beyond
   the projection to local metres: it differences two means, where the fit
   solves normal equations. Agreement between them is the evidence that
   the fit is right. On the 20 flights where both speak they agree to a
   median 1.4 km/h in speed and 14 degrees in direction, correlating at
   0.65. Restricted to the same circle pairs, so that sampling cannot
   explain a gap, the fit reads 0.30 km/h higher with a standard error of
   0.24 (t = 1.2): no detectable bias between the methods.

   Where they do differ per flight it is the centroid method's small
   sample, not a bias: 11 of those 20 flights give it three pairs or
   fewer, and the five largest gaps all come from flights where it has
   exactly one. One further difference is structural and worth knowing.
   The centroid headline is the MEDIAN OF PER-PAIR MAGNITUDES, and the
   magnitude of a noisy vector is biased upward, so in light wind it
   overshoots: drawing 25 pairs from a true 0.75 m/s with the 1 m/s
   per-pair noise measured here, median-of-magnitudes returns 1.34 m/s
   while the fit's magnitude-of-the-mean returns 0.77. That is the whole
   of the worst disagreement in the set -- 20261125 reads 5.7 km/h by
   centroid and 2.7 by fit, which those two numbers reproduce almost
   exactly from one true wind. The fit is the better-behaved statistic in
   light air for that reason, and the centroid figure is kept as it is
   rather than "fixed", because its value here is being arrived at a
   different way.
3. **Whole-flight airspeed grid search** -- a weaker cross-check, kept
   because it uses the straight-flight parts of the track that neither
   circle method looks at.

The whole-flight grid search (docs/igc_analyze.py lines 316-337) finds the
wind vector that makes computed airspeed most constant. It is kept only as
an independent cross-check, because its core assumption -- constant
airspeed -- is false in practice: a pilot slows in a thermal and speeds up
on glide. Across 28 real flights it reads 4.6-15.3 km/h (median 8.7) where
circle drift reads 1.9-13.2 (median 5.8), so the fit runs about 2 km/h high.
The two correlate at 0.57 and their directions agree to a median of 23
degrees, within 30 degrees on 70% of flights.

Accuracy rests entirely on measuring drift over *whole* circles. The
prototype compared the first half of a turn run against the second half,
which is only unbiased when the run happens to hold an even number of
circles: on an odd run each half carries a leftover semicircle, and two
opposing semicircle centroids sit about 1.27 radii apart whatever the wind
is doing. On a 50 m circle that invents roughly 19 km/h of wind out of
still air. This module instead splits each run into complete 360-degree
windows -- over a full turn the geometry cancels exactly, leaving the
centre -- and differences successive centres. On synthetic flights with a
known wind injected it now recovers the speed to 0.1 km/h and the direction
to within a degree, and reports 0.0 km/h in still air.

The cost is sample count: two full circles in one run are needed for a
single estimate, so 8 of the 28 flights yield none. That is what the
per-circle fit exists to fix.

**The per-circle fit.** With rotation rate `w` held fixed the model

    x(t) = cx + dx*t + A*sin(w t) + B*cos(w t)
    y(t) = cy + dy*t + A*cos(w t) - B*sin(w t)

is *linear* in (cx, cy, dx, dy, A, B) -- the same A and B appear in both
rows, which is what makes it one circle rather than an ellipse, and the
radius comes back as hypot(A, B). So the only nonlinear parameter is `w`,
found by a bracketed 1-D search with the six linear ones profiled out at
each step. No gradient descent, no starting-point sensitivity, and the
covariance falls out of the normal equations.

Why this is not the same trap as the semicircle bug below: that bug came
from a statistic (the gap between two half-circle centroids) that is
nonzero in still air by construction. This fit has the wind as an explicit
free parameter, so in still air the drift term is free to come out at
exactly zero -- and on a noiseless synthetic circle it does, to machine
precision, which is the first thing the tests check.

What the fit cannot do is tell you how wrong it is. Its formal covariance
assumes independent position errors, and GPS error is autocorrelated while
the pilot's radius breathes, so the raw standard error reads about 4.5x
too small -- see `wind_fit_stderr_inflation` in config.py for the three
independent measurements of that factor. Two further guards: a partial arc
is rejected outright rather than down-weighted, because aliasing the
circle's geometry onto the drift term *biases* it (up to 2.4 m/s over half
a turn) rather than just widening it; and where several circles are
available the stated error is scaled up by the square root of their
reduced chi-square, so circles that disagree more than they claim to say
so instead of being averaged into false precision.

The sharpest check of all costs nothing and is run over real flights in
the tests: **wind does not care which way the pilot turns, and circle
geometry does.** Every artefact in this family -- the semicircle bug, a
partial arc aliasing onto the drift term, an entry transient -- reverses
sign with the direction of rotation. Across 160 right-hand and 124
left-hand fitted circles, the mean right-minus-left drift is +0.26 m/s
east (t = 0.85) and +0.11 m/s north (t = 0.94): no handedness. The
semicircle bug on a 36 m circle over 22 s would have shown 5.3 m/s there.

Coverage: 26 of the 28 flights now carry a fitted wind, against 20 from
centroid differencing. The two that do not never complete a single circle
-- a 12-minute sledder and an 8-turn flight of shallow arcs -- and they
fall back to the whole-flight fit at low confidence, which is the honest
answer rather than a coverage failure.

The whole-flight fit's "fitted airspeed" byproduct was removed. Across
those 28 flights it varied by a standard deviation of 0.71 km/h -- it was
reporting the wing's trim speed, which the pilot already knows.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import Config
from .geo import local_xy
from .geo import signed_heading_delta
from .metrics import fmt_utc
from .parser import FixSeries
from .segments import Turn
from .series import DerivedSeries


@dataclass
class CircleDrift:
    start_utc: str
    duration_s: float
    drift_kmh: float
    drift_toward_deg: float


@dataclass
class CircleFit:
    """One circle's least-squares solution for centre + radius + drift.

    `drift_stderr_kmh` is already inflated by
    `config.wind_fit_stderr_inflation`, so it is the number to quote --
    the raw covariance figure is optimistic by that factor and is never
    reported on its own.
    """

    start_utc: str
    duration_s: float
    radius_m: float
    turn_rate_deg_s: float  # signed; positive = clockwise/right
    swept_deg: float
    drift_kmh: float
    drift_toward_deg: float
    drift_stderr_kmh: float
    residual_rms_m: float


@dataclass
class WindEstimate:
    """Wind from circling, headline figure first and both cross-checks kept.

    `speed_kmh` and `from_deg` come from the per-circle least-squares fit
    where any circle was well enough conditioned to fit, from successive
    circle centroids where none was, and from the whole-flight airspeed fit
    on a flight with no circles at all. `source` says which, and nothing
    else in the object changes meaning with it.

    `speed_stderr_kmh` and `from_stderr_deg` are real propagated
    uncertainties from the fit's covariance. `speed_p25_kmh`/
    `speed_p75_kmh` are the older, coarser bound -- the middle half of the
    per-circle *centroid-drift* estimates -- and are kept because they rest
    on no error model at all.
    """

    speed_kmh: float | None
    from_deg: float | None
    n_circles: int  # centroid-drift samples: circles per run, minus one
    source: str  # 'circle-fit', 'circle-drift', 'whole-flight fit', 'none'
    confidence: str  # 'good', 'moderate' or 'low'

    # Uncertainty on the speed: the interquartile range across circles.
    speed_p25_kmh: float | None = None
    speed_p75_kmh: float | None = None

    # How tightly the per-circle directions agree, 0 (random) to 1
    # (identical). From the centroid-drift samples.
    direction_consistency: float | None = None

    # --- the per-circle least-squares fit ---
    # How many circles were fitted successfully, and how many were offered
    # to the fit and rejected as ill-conditioned. A high rejection share is
    # itself information: it means the pilot was S-ing rather than circling.
    n_fit_circles: int = 0
    n_fit_circles_rejected: int = 0
    # Standard error on the headline speed, and on its direction. Both
    # carry the inflation factor and the chi-square scaling. `from_stderr_
    # deg` is None when the drift is too small for a direction to exist --
    # nil wind has a speed but no bearing.
    speed_stderr_kmh: float | None = None
    from_stderr_deg: float | None = None
    # Do the per-circle fits agree with each other as well as they claim?
    # 1 means exactly; above 1 means the circles scatter more than their
    # own error bars, and the quoted error has been widened by its square
    # root to say so. None with fewer than two circles.
    fit_reduced_chi_square: float | None = None
    # Median RMS distance of the fixes from their fitted drifting circle.
    # A few metres is GPS noise; much more means the track was not a
    # circle and the parameters describe nothing.
    fit_residual_rms_m: float | None = None

    # --- cross-check 1: successive circle centroids ---
    # The previous headline method, now reported alongside. Independent of
    # the fit, so the gap between them is the real evidence either works.
    drift_speed_kmh: float | None = None
    drift_from_deg: float | None = None
    # Degrees between the fit's direction and the centroid method's.
    drift_agreement_deg: float | None = None

    # --- cross-check 2: the whole-flight airspeed fit ---
    fit_speed_kmh: float | None = None
    fit_from_deg: float | None = None
    fit_rms_ms: float | None = None
    # Degrees between the headline direction and the whole-flight fit's.
    direction_agreement_deg: float | None = None

    circle_drifts: list[CircleDrift] = field(default_factory=list)
    circle_fits: list[CircleFit] = field(default_factory=list)


def _grid_search_wind(
    fixes: FixSeries, series: DerivedSeries, config: Config
) -> tuple[float, float, float, float]:
    """Find the wind vector minimizing airspeed variance.

    Returns (wx, wy, fitted_airspeed_ms, rms_ms) in local metres/second.
    Vectorized over the whole grid at once rather than the prototype's
    nested Python loop over 161x161 candidates.
    """
    lat0, lon0 = float(np.mean(fixes.lat)), float(np.mean(fixes.lon))
    x, y = local_xy(fixes.lat, fixes.lon, lat0, lon0)
    t = fixes.t_s.astype(float)

    n = len(fixes)
    if n < 11:
        return 0.0, 0.0, float("nan"), float("nan")

    # Centred velocity, matching the prototype's (i+1 - i-1) / dt form.
    dt = np.maximum(t[2:] - t[:-2], 1.0)
    vx = (x[2:] - x[:-2]) / dt
    vy = (y[2:] - y[:-2]) / dt
    # Drop a few samples at each end, where launch and landing dominate.
    vx, vy = vx[4:-4], vy[4:-4]
    if len(vx) == 0:
        return 0.0, 0.0, float("nan"), float("nan")

    step = config.wind_grid_search_step_ms
    limit = config.wind_grid_search_range_ms
    candidates = np.arange(-limit, limit + step / 2, step)

    # Evaluated one wx row at a time: the full grid x samples array would be
    # gigabytes on a long flight, and a row at a time is still fully
    # vectorized.
    best_var = np.inf
    best_wx = best_wy = 0.0
    best_airspeed = float("nan")
    for wx_candidate in candidates:
        speeds = np.hypot(
            vx[None, :] - wx_candidate,
            vy[None, :] - candidates[:, None],
        )
        means = speeds.mean(axis=1)
        variances = speeds.var(axis=1)
        row_best = int(np.argmin(variances))
        if variances[row_best] < best_var:
            best_var = float(variances[row_best])
            best_wx = float(wx_candidate)
            best_wy = float(candidates[row_best])
            best_airspeed = float(means[row_best])

    return best_wx, best_wy, best_airspeed, float(np.sqrt(best_var))


DEGREES_PER_CIRCLE = 360.0


def _split_into_circles(
    heading_deg: np.ndarray, start: int, end: int
) -> list[tuple[int, int]]:
    """Cut one turn run into consecutive windows of one full circle each.

    Splitting by cumulative heading change rather than by time keeps each
    window a complete turn even as the bank angle varies through a climb.
    Only whole circles are returned: a partial one has a biased centroid,
    which is the whole problem this function exists to avoid.
    """
    window = heading_deg[start : end + 1]
    if len(window) < 3:
        return []
    cumulative = np.cumsum(np.abs(signed_heading_delta(window[:-1], window[1:])))

    spans: list[tuple[int, int]] = []
    segment_start = start
    target = DEGREES_PER_CIRCLE
    for offset, total in enumerate(cumulative):
        if total >= target:
            segment_end = start + offset + 1
            if segment_end > segment_start + 1:
                spans.append((segment_start, segment_end))
            segment_start = segment_end
            target = total + DEGREES_PER_CIRCLE
    return spans


def _centroid(
    x: np.ndarray, y: np.ndarray, t: np.ndarray, a: int, b: int
) -> tuple[float, float, float]:
    """Centre and mid-time of one full circle.

    Averaged over a complete 360 degrees the circle's own geometry cancels,
    leaving the position of its centre. That is what makes differencing
    successive centres a clean measurement of drift -- averaging over a
    partial circle would leave a geometric offset far larger than the wind.
    """
    return (
        float(np.mean(x[a : b + 1])),
        float(np.mean(y[a : b + 1])),
        float((t[a] + t[b]) / 2.0),
    )


def _circle_drifts(
    fixes: FixSeries, series: DerivedSeries, turns: list[Turn], config: Config
) -> list[CircleDrift]:
    """Drift between the centres of successive full circles.

    This replaces the prototype's first-half-versus-second-half comparison
    (docs/igc_detail.py lines 464-476), which is only unbiased when a turn
    run happens to contain an even number of circles. On an odd run each
    half carries a leftover half-circle, and the two semicircle centroids
    sit about 1.27 radii apart no matter what the wind is doing -- enough to
    invent 15-20 km/h of wind out of still air.
    """
    lat0, lon0 = float(np.mean(fixes.lat)), float(np.mean(fixes.lon))
    x, y = local_xy(fixes.lat, fixes.lon, lat0, lon0)
    t = fixes.t_s.astype(float)

    drifts: list[CircleDrift] = []
    for turn in turns:
        if abs(turn.degrees_turned) < config.wind_min_circle_deg_for_drift:
            continue
        spans = _split_into_circles(series.heading_deg, turn.start_idx, turn.end_idx)
        if len(spans) < 2:
            # One circle gives a centre but nothing to compare it against.
            continue
        centres = [_centroid(x, y, t, a, b) for a, b in spans]
        for (cx1, cy1, t1), (cx2, cy2, t2) in zip(centres, centres[1:]):
            span = max(t2 - t1, 1.0)
            dx = (cx2 - cx1) / span
            dy = (cy2 - cy1) / span
            drifts.append(
                CircleDrift(
                    start_utc=fmt_utc(t1),
                    duration_s=span,
                    drift_kmh=float(np.hypot(dx, dy) * 3.6),
                    drift_toward_deg=float(
                        (np.degrees(np.arctan2(dx, dy)) + 360) % 360
                    ),
                )
            )
    return drifts


# Index of the drift velocity inside the parameter vector built by
# `_design`, named rather than written as a bare 2 wherever the covariance
# block is sliced out.
_DRIFT = slice(2, 4)
_N_PARAMS = 7  # cx, cy, dx, dy, A, B, omega


def _design(t: np.ndarray, omega: float) -> np.ndarray:
    """Rows of the linear model at a fixed rotation rate.

    Stacked as all the x observations then all the y observations, so one
    matrix solves both coordinates against one shared (A, B). Sharing them
    is what constrains the solution to a circle; letting x and y carry
    their own amplitudes would fit an axis-aligned ellipse instead and
    would soak up part of the drift.
    """
    n = len(t)
    s, c = np.sin(omega * t), np.cos(omega * t)
    zero, one = np.zeros(n), np.ones(n)
    return np.vstack(
        [
            np.column_stack([one, zero, t, zero, s, c]),
            np.column_stack([zero, one, zero, t, c, -s]),
        ]
    )


def _profile(
    t: np.ndarray, obs: np.ndarray, omega: float
) -> tuple[np.ndarray, float]:
    """Best linear parameters at this rotation rate, and the residual sum.

    Profiling the six linear parameters out leaves the rotation rate as the
    only thing to search over, which is why this needs no starting guess
    for the geometry and cannot land in a local minimum of the centre.
    """
    design = _design(t, omega)
    beta, *_ = np.linalg.lstsq(design, obs, rcond=None)
    residual = obs - design @ beta
    return beta, float(residual @ residual)


def _solve_omega(
    t: np.ndarray, obs: np.ndarray, lo: float, hi: float
) -> float:
    """Rotation rate minimising the profiled residual, over [lo, hi].

    A coarse scan first because the profiled residual is not guaranteed
    unimodal over the whole bracket -- a rate near a harmonic of the true
    one can fit a plausible circle -- then golden section inside the
    winning cell, which needs no derivative. Bisection on a derivative
    would be faster and would happily converge onto the wrong minimum.
    """
    grid = np.linspace(lo, hi, 41)
    scores = [_profile(t, obs, w)[1] for w in grid]
    best = int(np.argmin(scores))
    a = grid[max(best - 1, 0)]
    b = grid[min(best + 1, len(grid) - 1)]

    inv_phi = (np.sqrt(5.0) - 1.0) / 2.0
    c = b - inv_phi * (b - a)
    d = a + inv_phi * (b - a)
    fc, fd = _profile(t, obs, c)[1], _profile(t, obs, d)[1]
    # 40 contractions take the bracket to 1e-8 of its width, far below the
    # precision any of this is reported at.
    for _ in range(40):
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - inv_phi * (b - a)
            fc = _profile(t, obs, c)[1]
        else:
            a, c, fc = c, d, fd
            d = a + inv_phi * (b - a)
            fd = _profile(t, obs, d)[1]
    return float((a + b) / 2.0)


def _covariance(
    t: np.ndarray, omega: float, beta: np.ndarray, rss: float, config_floor: float
) -> np.ndarray | None:
    """Parameter covariance at the solution, rotation rate included.

    The rotation rate has to be in the Jacobian even though it was found
    by a separate search: it is correlated with the drift (turn a little
    slower and some of the circle looks like translation), and omitting it
    would understate the drift error. Its column is the model's derivative
    with respect to omega, evaluated at the solution.

    Columns are normalised before inversion and the scaling undone after.
    The raw columns span four orders of magnitude -- a column of ones next
    to one of radius-times-seconds -- and inverting that directly loses
    most of the precision in the result.
    """
    n = len(t)
    _, _, _, _, a_amp, b_amp = beta
    s, c = np.sin(omega * t), np.cos(omega * t)
    jacobian = np.column_stack(
        [
            _design(t, omega),
            np.concatenate(
                [a_amp * t * c - b_amp * t * s, -a_amp * t * s - b_amp * t * c]
            ),
        ]
    )

    dof = 2 * n - _N_PARAMS
    if dof <= 0:
        return None
    # A residual below the GPS's own noise floor is not evidence of a
    # better-determined circle, it is evidence the positions were smoothed
    # or synthesised. Without this a zero-residual fit reports zero error
    # and infinite confidence -- which is how a least-squares fit lies.
    rss = max(rss, 2 * n * config_floor**2)
    scale = np.linalg.norm(jacobian, axis=0)
    if not np.all(np.isfinite(scale)) or np.any(scale <= 0):
        return None
    normal = (jacobian / scale).T @ (jacobian / scale)
    try:
        inverse = np.linalg.inv(normal)
    except np.linalg.LinAlgError:
        return None
    covariance = (rss / dof) * inverse / np.outer(scale, scale)
    if not np.all(np.isfinite(covariance)):
        return None
    return covariance


def _fit_one_circle(
    t: np.ndarray, x: np.ndarray, y: np.ndarray, turn_sign: float, config: Config
) -> tuple[np.ndarray, np.ndarray, dict] | None:
    """Fit one circle; None when the result does not constrain the wind.

    Returns (drift vector in m/s, its 2x2 covariance, diagnostics). The
    covariance returned here is the raw statistical one -- the inflation
    factor is applied once, by the caller, so it appears in exactly one
    place.
    """
    n = len(t)
    if n < config.wind_fit_min_fixes:
        return None
    span = float(t[-1] - t[0])
    if span <= 0:
        return None

    # Time centred on the circle, which decorrelates the centre from the
    # drift and makes (cx, cy) the centre at mid-circle -- the position the
    # centroid method also reports. Drift is unaffected by the shift.
    t = t - float(np.mean(t))
    obs = np.concatenate([x, y])
    if not np.all(np.isfinite(obs)):
        return None

    # One span is one circle by construction, so 2*pi/span is the rotation
    # rate to within how unevenly the pilot flew it; the bracket is a
    # multiple of that, signed by which way the turn went.
    nominal = turn_sign * 2.0 * np.pi / span
    lo = nominal * config.wind_fit_omega_bracket_lo
    hi = nominal * config.wind_fit_omega_bracket_hi
    omega = _solve_omega(t, obs, min(lo, hi), max(lo, hi))

    # A solution pinned to the bracket means the search never found a
    # minimum, so the geometry is whatever the edge happened to allow.
    edge = 0.01 * abs(hi - lo)
    if abs(omega - lo) < edge or abs(omega - hi) < edge:
        return None

    beta, rss = _profile(t, obs, omega)
    cx, cy, dx, dy, a_amp, b_amp = beta
    radius = float(np.hypot(a_amp, b_amp))
    residual_rms = float(np.sqrt(rss / (2 * n)))
    swept = abs(float(np.degrees(omega)) * span)

    if not (config.wind_fit_min_radius_m <= radius <= config.wind_fit_max_radius_m):
        return None
    if residual_rms > config.wind_fit_max_residual_m:
        return None
    if swept < config.wind_fit_min_sweep_deg:
        return None

    covariance = _covariance(
        t, omega, beta, rss, config.wind_fit_min_residual_m
    )
    if covariance is None:
        return None
    drift_cov = covariance[_DRIFT, _DRIFT]
    if drift_cov[0, 0] <= 0 or drift_cov[1, 1] <= 0:
        return None

    return (
        np.array([dx, dy]),
        drift_cov,
        {
            "radius_m": radius,
            "residual_rms_m": residual_rms,
            "swept_deg": swept,
            "turn_rate_deg_s": float(np.degrees(omega)),
            "centre": (float(cx), float(cy)),
            "duration_s": span,
        },
    )


def _speed_and_bearing_errors(
    drift: np.ndarray, covariance: np.ndarray
) -> tuple[float, float, float, float]:
    """Drift speed and downwind bearing with their standard errors.

    The covariance is resolved onto the drift direction and across it: the
    along-drift component is the speed's error, the across-drift component
    divided by the speed is the bearing's. That division is why a near-zero
    drift has no usable bearing -- correctly, since calm air has no wind
    direction to report.
    """
    speed = float(np.hypot(*drift))
    if speed <= 0:
        # No direction at all. Report the larger axis as the speed error so
        # the figure still carries a bound.
        return 0.0, float(np.sqrt(max(covariance[0, 0], covariance[1, 1]))), 0.0, 180.0

    along = drift / speed
    across = np.array([-along[1], along[0]])
    speed_err = float(np.sqrt(max(along @ covariance @ along, 0.0)))
    across_err = float(np.sqrt(max(across @ covariance @ across, 0.0)))
    bearing_deg = float((np.degrees(np.arctan2(drift[0], drift[1])) + 360) % 360)
    # Capped at 180: beyond that the bearing is uniform on the circle and a
    # larger number would imply information that is not there.
    bearing_err = min(float(np.degrees(across_err / speed)), 180.0)
    return speed, speed_err, bearing_deg, bearing_err


def _combine_circles(
    drifts: list[np.ndarray], covariances: list[np.ndarray]
) -> tuple[np.ndarray, np.ndarray, float | None]:
    """Inverse-variance mean of the per-circle drift vectors.

    Weighting by the inverse covariance rather than averaging plainly lets
    a tight circle count for more than a sloppy one, and the combined
    covariance comes out of the same algebra.

    With more than one circle the result is then checked against itself:
    the reduced chi-square asks whether the circles scatter by as much as
    their error bars claim. Where they scatter more -- the wind genuinely
    varied, or the error bars are still optimistic -- the combined
    covariance is scaled by that factor, so the quoted error widens instead
    of shrinking as 1/sqrt(n) toward false precision. Scaling is one-way on
    purpose: circles that agree better than chance does not license
    claiming a smaller error than the model supports.
    """
    weight = np.zeros((2, 2))
    weighted = np.zeros(2)
    inverses = []
    for drift, covariance in zip(drifts, covariances):
        inverse = np.linalg.inv(covariance)
        inverses.append(inverse)
        weight += inverse
        weighted += inverse @ drift
    combined_cov = np.linalg.inv(weight)
    mean = combined_cov @ weighted

    if len(drifts) < 2:
        return mean, combined_cov, None

    chi_square = sum(
        float((drift - mean) @ inverse @ (drift - mean))
        for drift, inverse in zip(drifts, inverses)
    )
    dof = 2 * (len(drifts) - 1)
    reduced = chi_square / dof
    if reduced > 1.0:
        combined_cov = combined_cov * reduced
    return mean, combined_cov, float(reduced)


def _circle_fits(
    fixes: FixSeries, series: DerivedSeries, turns: list[Turn], config: Config
) -> tuple[list[CircleFit], list[np.ndarray], list[np.ndarray], int]:
    """Fit every full circle in the flight independently.

    Every circle is fitted, including the only circle of a turn run -- the
    whole point of the method. The centroid cross-check has to throw those
    runs away because it needs a second centre to difference against, which
    is why it is silent on flights that never held a thermal for two turns.
    """
    lat0, lon0 = float(np.mean(fixes.lat)), float(np.mean(fixes.lon))
    x, y = local_xy(fixes.lat, fixes.lon, lat0, lon0)
    t = fixes.t_s.astype(float)
    inflation = config.wind_fit_stderr_inflation

    records: list[CircleFit] = []
    drifts: list[np.ndarray] = []
    covariances: list[np.ndarray] = []
    rejected = 0

    for turn in turns:
        if abs(turn.degrees_turned) < config.wind_min_circle_deg_for_drift:
            continue
        turn_sign = 1.0 if turn.degrees_turned >= 0 else -1.0
        for a, b in _split_into_circles(series.heading_deg, turn.start_idx, turn.end_idx):
            result = _fit_one_circle(
                t[a : b + 1], x[a : b + 1], y[a : b + 1], turn_sign, config
            )
            if result is None:
                rejected += 1
                continue
            drift, raw_cov, diag = result
            # The inflation lands on the covariance, not on the reported
            # number, so that combining circles and the chi-square check
            # both see the honest weights.
            covariance = raw_cov * inflation**2
            speed, speed_err, bearing, _ = _speed_and_bearing_errors(drift, covariance)
            drifts.append(drift)
            covariances.append(covariance)
            records.append(
                CircleFit(
                    start_utc=fmt_utc(float(t[a])),
                    duration_s=diag["duration_s"],
                    radius_m=diag["radius_m"],
                    turn_rate_deg_s=diag["turn_rate_deg_s"],
                    swept_deg=diag["swept_deg"],
                    drift_kmh=speed * 3.6,
                    drift_toward_deg=bearing,
                    drift_stderr_kmh=speed_err * 3.6,
                    residual_rms_m=diag["residual_rms_m"],
                )
            )
    return records, drifts, covariances, rejected


def _circular_mean(
    directions_deg: np.ndarray, weights: np.ndarray
) -> tuple[float, float]:
    """Mean of a set of bearings, plus how tightly they agree.

    Bearings can't be averaged arithmetically -- 350 and 10 average to 180,
    the opposite direction -- so they are summed as unit vectors instead.
    Weighting by drift speed lets the better-determined circles count for
    more: a circle that barely moved has a near-arbitrary drift bearing.

    Returns (mean bearing, consistency) where consistency is the resultant
    length: 0 for randomly scattered directions, 1 for identical ones.
    """
    radians = np.radians(directions_deg)
    total = float(np.sum(weights))
    if total <= 0:
        return float("nan"), 0.0
    cx = float(np.average(np.cos(radians), weights=weights))
    cy = float(np.average(np.sin(radians), weights=weights))
    mean = (np.degrees(np.arctan2(cy, cx)) + 360) % 360
    return float(mean), float(np.hypot(cx, cy))


def _bearing_difference(a: float, b: float) -> float:
    """Smallest angle between two bearings, 0 to 180."""
    return float(abs((a - b + 180) % 360 - 180))


def estimate_wind(
    fixes: FixSeries, series: DerivedSeries, turns: list[Turn], config: Config
) -> WindEstimate:
    """Estimate wind from every method that this flight supports.

    The per-circle fit leads where it has a usable circle, because it is
    never worse informed than the centroid method: it uses each circle of
    every run, where differencing centroids uses one fewer per run and
    nothing at all from a run with a single circle. The centroid method
    then has to earn its place by agreeing, and `drift_agreement_deg` is
    where that shows.
    """
    wx, wy, _airspeed_ms, rms = _grid_search_wind(fixes, series, config)
    fit_speed = float(np.hypot(wx, wy) * 3.6)
    fit_from = float((np.degrees(np.arctan2(-wx, -wy)) + 360) % 360)
    if np.isnan(rms):
        fit_speed = fit_from = None  # type: ignore[assignment]
    whole_flight = dict(
        fit_speed_kmh=fit_speed,
        fit_from_deg=fit_from,
        fit_rms_ms=None if np.isnan(rms) else rms,
    )

    drifts = _circle_drifts(fixes, series, turns, config)
    fit_records, drift_vectors, covariances, rejected = _circle_fits(
        fixes, series, turns, config
    )

    # --- the centroid cross-check, unchanged ---
    drift_speed = drift_from = None
    consistency = p25 = p75 = None
    if drifts:
        speeds = np.array([d.drift_kmh for d in drifts])
        bearings = np.array([d.drift_toward_deg for d in drifts])
        # Drift points downwind, so the wind comes from the opposite bearing.
        toward, consistency = _circular_mean(bearings, speeds)
        drift_from = (toward + 180) % 360
        drift_speed = float(np.median(speeds))
        p25, p75 = (float(v) for v in np.percentile(speeds, [25, 75]))

    common = dict(
        n_circles=len(drifts),
        speed_p25_kmh=p25,
        speed_p75_kmh=p75,
        direction_consistency=consistency,
        n_fit_circles=len(fit_records),
        n_fit_circles_rejected=rejected,
        drift_speed_kmh=drift_speed,
        drift_from_deg=drift_from,
        circle_drifts=drifts,
        circle_fits=fit_records,
        **whole_flight,
    )

    if drift_vectors:
        mean, covariance, reduced_chi = _combine_circles(drift_vectors, covariances)
        speed_ms, speed_err_ms, toward, toward_err = _speed_and_bearing_errors(
            mean, covariance
        )
        from_deg = (toward + 180) % 360
        speed_kmh = speed_ms * 3.6
        speed_stderr_kmh = speed_err_ms * 3.6

        # Signal-to-noise on the vector itself. This is what separates "the
        # wind was 3 km/h from the south-west" from "the wind was too light
        # for this flight to tell you where it came from".
        snr = speed_ms / speed_err_ms if speed_err_ms > 0 else float("inf")
        if snr >= config.wind_fit_good_snr and (
            len(fit_records) >= config.wind_fit_good_min_circles
        ):
            confidence = "good"
        elif snr >= config.wind_fit_moderate_snr:
            confidence = "moderate"
        else:
            confidence = "low"

        return WindEstimate(
            speed_kmh=speed_kmh,
            from_deg=from_deg,
            source="circle-fit",
            confidence=confidence,
            speed_stderr_kmh=speed_stderr_kmh,
            # Withheld rather than capped when the drift is not resolved:
            # a bearing good to "+/- 180 degrees" is not a bearing.
            from_stderr_deg=None if toward_err >= 180.0 else toward_err,
            fit_reduced_chi_square=reduced_chi,
            fit_residual_rms_m=float(
                np.median([r.residual_rms_m for r in fit_records])
            ),
            drift_agreement_deg=(
                _bearing_difference(from_deg, drift_from)
                if drift_from is not None
                else None
            ),
            direction_agreement_deg=(
                _bearing_difference(from_deg, fit_from)
                if fit_from is not None
                else None
            ),
            **common,
        )

    if drifts:
        # Circles existed but none of them was a circle the fit could use --
        # S-turns, or arcs too partial to separate drift from geometry.
        # Differencing centroids still works on the pairs, so it leads here.
        if len(drifts) >= 5 and consistency >= 0.8:
            confidence = "good"
        elif len(drifts) >= 3 and consistency >= 0.6:
            confidence = "moderate"
        else:
            confidence = "low"
        return WindEstimate(
            speed_kmh=drift_speed,
            from_deg=drift_from,
            source="circle-drift",
            confidence=confidence,
            # No fit direction to compare against, so there is no agreement
            # to report rather than a zero one.
            direction_agreement_deg=(
                _bearing_difference(drift_from, fit_from)
                if fit_from is not None
                else None
            ),
            **common,
        )

    # Nothing circled, so there is no direct measurement. Report the
    # whole-flight fit and say where it came from, since on a straight
    # flight it is poorly constrained by construction.
    return WindEstimate(
        speed_kmh=fit_speed,
        from_deg=fit_from,
        source="whole-flight fit" if fit_speed is not None else "none",
        confidence="low",
        **common,
    )

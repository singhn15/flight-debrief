"""The analysis pipeline: file in, one Analysis object out.

Everything that computes a number lives upstream of here; this module only
wires the stages together so the CLI, the tests and any later report or
trend-store code all consume the exact same result object.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from .config import Config
from .flags import Flag, compute_flags
from .metrics import FlightMetrics, compute_metrics
from .opportunities import Opportunities, find_opportunities
from .parser import (
    Flight,
    FixSeries,
    glider_type,
    has_real_barometer,
    parse_igc,
    recorder_type,
)
from .polar import FlightPolar, compute_polar
from .segments import Segments, compute_segments
from .series import DerivedSeries, compute_series
from .terrain import (
    ElevationModel,
    TerrainProfile,
    TerrainSummary,
    profile as terrain_profile,
    summarise as summarise_terrain,
)
from .trim import Trim, detect_trim
from .wind import WindEstimate, estimate_wind


@dataclass
class Analysis:
    source_file: str
    date: str | None
    glider: str | None
    recorder: str | None
    n_fixes_total: int
    n_fixes_airborne: int
    n_lines_skipped: int
    extension_codes: list[str]
    has_barometer: bool
    # 'pressure' or 'gnss' -- which altitude every vertical figure came from.
    altitude_source: str
    trim_fell_back: bool
    warnings: list[str]

    metrics: FlightMetrics
    segments: Segments
    opportunities: Opportunities
    wind: WindEstimate
    terrain: TerrainSummary
    # Rule-based observations, each carrying the index range that triggered
    # it. Downstream of everything above on purpose: the rules compose the
    # turns, encounters and baseline sink already computed rather than
    # deriving their own, so a flag can never disagree with the table it is
    # sitting next to.
    flags: list[Flag]
    polar: FlightPolar

    # Retained for callers that want the raw series (e.g. future charting);
    # excluded from JSON output, which would otherwise be megabytes.
    flight: Flight
    airborne_fixes: FixSeries
    airborne_series: DerivedSeries
    trim: Trim
    terrain_profile: TerrainProfile


def choose_altitude_source(fixes: FixSeries) -> tuple[FixSeries, str]:
    """Pick the altitude series everything vertical will be computed from.

    Pressure altitude is preferred because it is smoother, but some logs
    don't have it: a phone without a barometer (or one that didn't grant
    the sensor) writes a constant, usually zero, while still claiming
    `HFPRSVARIO:Internal` in the header. Taking that at face value produces
    a flight with no altitude at all.

    Where the pressure channel is unusable, GNSS altitude is substituted
    into its place so the rest of the pipeline is unchanged, and the
    substitution is reported so the figures can be read with the right
    amount of trust. GPS altitude is noisier, which the two-stage vario
    smoothing softens but does not remove.
    """
    if has_real_barometer(fixes):
        return fixes, "pressure"
    return replace(fixes, pressure_alt_m=fixes.gnss_alt_m.copy()), "gnss"


def analyze(
    path: str | Path,
    config: Config | None = None,
    elevation: ElevationModel | None = None,
) -> Analysis:
    """Run the full analysis pipeline over one IGC file.

    `elevation` supplies ground elevation for the height-above-ground
    figures. The default is a cache-only model that never reaches the
    network, so analysing a file is always a local, predictable operation;
    `store.import_flight` passes a fetching model instead, which makes
    import the one step that downloads anything.
    """
    config = config or Config()
    elevation = elevation or ElevationModel(allow_fetch=False)
    flight = parse_igc(path)

    fixes, altitude_source = choose_altitude_source(flight.fixes)

    # Trim is detected on the full-file series, then every metric is
    # recomputed on the airborne slice so smoothing windows don't reach back
    # into ground time.
    full_series = compute_series(fixes, config)
    trim = detect_trim(full_series, config)
    airborne = fixes.slice(trim.launch_idx, trim.landing_idx)
    series = compute_series(airborne, config)

    metrics = compute_metrics(airborne, series, config)
    segments = compute_segments(airborne, series, config)
    opportunities = find_opportunities(
        airborne, series, config, metrics.baseline_sink_ms
    )
    wind = estimate_wind(airborne, series, segments.turns, config)
    flags = compute_flags(
        airborne, series, config, metrics, segments, opportunities
    )
    # The polar is computed per flight but is only useful pooled: one flight
    # at best contributes one point. It lives here anyway so the calm verdict
    # is frozen into the golden snapshots alongside everything else -- that
    # is what turns "the detector still rejects the thermic days" into a
    # regression test rather than a claim.
    polar = compute_polar(airborne, series, segments, config)

    # Terrain is calibrated on the whole file, which is where the ground
    # time at each end lives, then sliced to the airborne window.
    full_terrain = terrain_profile(
        flight.fixes, elevation, had_ground_time=not trim.fell_back
    )
    air_terrain = full_terrain.slice(trim.launch_idx, trim.landing_idx)
    terrain = summarise_terrain(air_terrain, airborne, config)

    warnings: list[str] = []
    baro = altitude_source == "pressure"
    if not baro:
        warnings.append(
            "This log has no usable pressure altitude, so every height and "
            "climb figure here comes from GPS altitude instead. GPS height "
            "is noisier than a barometer, so treat the vario-derived numbers "
            "(climb rates, lift encounters, glide ratio) as rough."
        )
    if trim.fell_back:
        warnings.append(
            "Launch/landing detection failed; metrics cover the whole file "
            "including ground time."
        )
    if metrics.airtime_s < 600:
        warnings.append(
            f"Short flight ({metrics.airtime_s / 60:.0f} min): thermal, wind "
            "and glide-ratio figures are based on little data."
        )
    # Three distinct ways the wind can be weak, and they want different
    # words: the fit ran but did not resolve the vector, no circle was
    # complete enough to fit, or nothing circled at all. Counting only
    # centroid-drift samples here used to call a flight with three fitted
    # circles "no circles on this flight".
    if wind.confidence == "low":
        if wind.n_fit_circles:
            warnings.append(
                f"Wind is poorly constrained on this flight: the "
                f"{wind.n_fit_circles} circle(s) fitted leave the speed at "
                f"{wind.speed_kmh:.1f} km/h give or take "
                f"{wind.speed_stderr_kmh:.1f}, which does not pin down a "
                "direction. Treat it as a hint, not a measurement."
            )
        elif wind.n_circles:
            warnings.append(
                f"Wind comes from differencing {wind.n_circles} circle "
                "centre(s); no circle was complete and steady enough to fit "
                "on its own, so treat it as a hint, not a measurement."
            )
        else:
            warnings.append(
                "No complete circle on this flight, so wind could not be "
                "measured directly; the figure shown is an inference from "
                "the whole flight and is unreliable."
            )
    if flight.n_lines_skipped:
        warnings.append(
            f"{flight.n_lines_skipped} malformed B record(s) skipped while parsing."
        )
    warnings.extend(full_terrain.warnings)

    return Analysis(
        source_file=Path(flight.source_path).name,
        date=flight.date,
        glider=glider_type(flight.headers),
        recorder=recorder_type(flight.headers),
        n_fixes_total=len(flight.fixes),
        n_fixes_airborne=len(airborne),
        n_lines_skipped=flight.n_lines_skipped,
        extension_codes=[ext.code for ext in flight.extensions],
        has_barometer=baro,
        altitude_source=altitude_source,
        trim_fell_back=trim.fell_back,
        warnings=warnings,
        metrics=metrics,
        segments=segments,
        opportunities=opportunities,
        wind=wind,
        terrain=terrain,
        flags=flags,
        polar=polar,
        flight=flight,
        airborne_fixes=airborne,
        airborne_series=series,
        trim=trim,
        terrain_profile=air_terrain,
    )

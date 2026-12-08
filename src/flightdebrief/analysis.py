"""The analysis pipeline: file in, one Analysis object out.

Everything that computes a number lives upstream of here; this module only
wires the stages together so the CLI, the tests and any later report or
trend-store code all consume the exact same result object.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import Config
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
from .segments import Segments, compute_segments
from .series import DerivedSeries, compute_series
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
    trim_fell_back: bool
    warnings: list[str]

    metrics: FlightMetrics
    segments: Segments
    opportunities: Opportunities
    wind: WindEstimate

    # Retained for callers that want the raw series (e.g. future charting);
    # excluded from JSON output, which would otherwise be megabytes.
    flight: Flight
    airborne_fixes: FixSeries
    airborne_series: DerivedSeries
    trim: Trim


def analyze(path: str | Path, config: Config | None = None) -> Analysis:
    """Run the full Phase 1 pipeline over one IGC file."""
    config = config or Config()
    flight = parse_igc(path)

    # Trim is detected on the full-file series, then every metric is
    # recomputed on the airborne slice so smoothing windows don't reach back
    # into ground time.
    full_series = compute_series(flight.fixes, config)
    trim = detect_trim(full_series, config)
    airborne = flight.fixes.slice(trim.launch_idx, trim.landing_idx)
    series = compute_series(airborne, config)

    metrics = compute_metrics(airborne, series, config)
    segments = compute_segments(airborne, series, config)
    opportunities = find_opportunities(
        airborne, series, config, metrics.baseline_sink_ms
    )
    wind = estimate_wind(airborne, series, segments.turns, config)

    warnings: list[str] = []
    baro = has_real_barometer(airborne)
    if not baro:
        warnings.append(
            "Pressure altitude mirrors GPS altitude: this log has no real "
            "barometer, so every vario-derived number here is unreliable."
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
    if wind.confidence == "low":
        warnings.append(
            "Wind estimate is poorly constrained -- treat it as a hint, not "
            "a measurement."
        )
    if flight.n_lines_skipped:
        warnings.append(
            f"{flight.n_lines_skipped} malformed B record(s) skipped while parsing."
        )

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
        trim_fell_back=trim.fell_back,
        warnings=warnings,
        metrics=metrics,
        segments=segments,
        opportunities=opportunities,
        wind=wind,
        flight=flight,
        airborne_fixes=airborne,
        airborne_series=series,
        trim=trim,
    )

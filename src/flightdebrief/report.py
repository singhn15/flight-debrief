"""Rendering an Analysis as text or as JSON.

Both renderers read the same Analysis object, so the human-readable report
and the machine-readable output cannot drift apart. The text layout follows
the prototypes' console sections, since that is the shape the pilot already
reads.
"""
from __future__ import annotations

from dataclasses import fields, is_dataclass
import math
from typing import Any

from .analysis import Analysis

# Fields holding raw series or parser internals -- useful in-process, far too
# large and too low-level for the JSON payload.
_JSON_EXCLUDE = {"flight", "airborne_fixes", "airborne_series", "trim"}


def _clean(value: Any) -> Any:
    """Recursively convert dataclasses to dicts, turning NaN/inf into None
    so the result is valid JSON rather than Python-only literals."""
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _clean(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, float):
        return None if (math.isnan(value) or math.isinf(value)) else round(value, 4)
    return value


def to_dict(analysis: Analysis) -> dict:
    """JSON-serializable view of an Analysis.

    This is the ingestion format for later phases (report charts, the
    multi-flight trend store), so it carries every computed number rather
    than only what the text report prints.
    """
    payload = {
        f.name: _clean(getattr(analysis, f.name))
        for f in fields(analysis)
        if f.name not in _JSON_EXCLUDE
    }
    return payload


def _fmt(value: float | None, spec: str = "%.1f", dash: str = "n/a") -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return dash
    return spec % value


def render_text(analysis: Analysis) -> str:
    """Human-readable report, mirroring the prototypes' section order."""
    m = analysis.metrics
    s = analysis.segments
    w = analysis.wind
    out: list[str] = []
    add = out.append

    def header(title: str) -> None:
        add("")
        add(title)
        add("-" * len(title))

    # --- file / flight identity ---
    add(f"FLIGHT DEBRIEF  {analysis.source_file}")
    add(
        f"date {analysis.date or 'unknown'}   glider {analysis.glider or 'unknown'}"
        f"   recorder {analysis.recorder or 'unknown'}"
    )
    add(
        f"{analysis.n_fixes_airborne} airborne fixes of {analysis.n_fixes_total}"
        f"   extensions {','.join(analysis.extension_codes) or 'none'}"
    )

    if analysis.warnings:
        header("WARNINGS")
        for warning in analysis.warnings:
            add(f"  ! {warning}")

    # --- the headline numbers ---
    header("FLIGHT")
    add(
        f"  launch   {m.launch_time_utc} UTC ({m.launch_time_local} local)"
        f"   {m.launch_alt_m:.0f} m"
    )
    add(
        f"  landing  {m.landing_time_utc} UTC ({m.landing_time_local} local)"
        f"   {m.landing_alt_m:.0f} m"
    )
    add(f"  airtime  {m.airtime_s / 60:.1f} min")
    add(
        f"  height   lost {m.height_lost_pressure_m:.0f} m pressure /"
        f" {m.height_lost_gnss_m:.0f} m GPS"
        f"   max {m.max_alt_m:.0f} m ({m.max_alt_above_launch_m:+.0f} m vs launch)"
    )
    add(
        f"  climb    +{m.total_climb_m:.0f} m up / -{m.total_descent_m:.0f} m down"
        f"   avg sink {m.avg_sink_ms:.2f} m/s"
    )
    add(
        f"  distance track {m.track_length_m / 1000:.2f} km"
        f"   launch->landing {m.straight_line_m / 1000:.2f} km"
        f"   max from launch {m.max_dist_from_launch_m / 1000:.2f} km"
    )
    add(
        f"  speed    mean {m.avg_speed_kmh:.1f} km/h   median {m.speed_median_kmh:.1f}"
        f"   p10-p90 {m.speed_p10_kmh:.0f}-{m.speed_p90_kmh:.0f}"
        f"   max(p98) {m.max_speed_kmh:.1f}"
    )

    # --- vario distribution ---
    header("VARIO")
    add(f"  extremes  +{m.max_climb_ms:.2f} / {m.max_sink_ms:.2f} m/s")
    add(
        f"  time      climbing {m.pct_time_climbing:.0f}%"
        f"   level {m.pct_time_level:.0f}%"
        f"   sink<-1.0 {m.pct_time_sink_worse_1_0:.0f}%"
        f"   sink<-1.5 {m.pct_time_sink_worse_1_5:.0f}%"
    )
    add(
        f"  straight {m.pct_straight:.0f}% at {m.mean_vario_straight_ms:+.2f} m/s"
        f"   turning {m.pct_turning:.0f}% at {m.mean_vario_turning_ms:+.2f} m/s"
    )
    add(
        f"  measured neutral-glide sink {_fmt(m.baseline_sink_ms, '%.2f')} m/s"
        " (this flight, not a polar)"
    )

    # --- lift found ---
    header(f"LIFT SEGMENTS ({len(s.lift)})")
    if not s.lift:
        add("  none above threshold")
    for seg in s.lift:
        add(
            f"  {seg.start_utc}  {seg.duration_s:3.0f}s  gain {seg.gain_m:+4.0f} m"
            f"  peak {seg.peak_vario_ms:+.1f} m/s"
            f"  gs {seg.avg_speed_kmh:2.0f} km/h"
            f"  heading change {seg.net_heading_change_deg:+5.0f} deg"
        )
    add("  (small heading change = flew straight through the lift)")

    # --- turns ---
    ts = s.turn_summary
    header(f"TURNS ({ts.n_turns}, of which {ts.n_big_circles} full circles)")
    for turn in s.turns:
        add(
            f"  {turn.start_utc}  {turn.duration_s:3.0f}s  {turn.degrees_turned:+5.0f} deg"
            f" {turn.direction:<5}  alt {turn.alt_change_m:+4.0f} m"
            f"  vario {turn.avg_vario_ms:+.1f}  rate {turn.mean_turn_rate_deg_s:4.1f} deg/s"
        )
    if ts.n_turns:
        add(
            f"  gained: {ts.n_gained} turns, {ts.total_gain_m:+.0f} m total,"
            f" mean rate {_fmt(ts.mean_rate_gained_deg_s)} deg/s"
        )
        add(
            f"  lost:   {ts.n_lost} turns, {ts.total_loss_m:+.0f} m total,"
            f" mean rate {_fmt(ts.mean_rate_lost_deg_s)} deg/s"
        )
        add(f"  share of turns that gained height: {ts.share_of_turns_gaining:.0%}")

    # --- thermals and glides ---
    header(f"THERMALS ({len(s.thermals)}) AND GLIDES")
    for thermal in s.thermals:
        add(
            f"  {thermal.start_utc}  {thermal.duration_s:3.0f}s"
            f"  gain {thermal.gain_m:+4.0f} m"
            f"  avg {thermal.avg_climb_ms:+.2f}  peak {thermal.peak_climb_ms:+.2f} m/s"
        )
    if s.best_thermal:
        add(
            f"  best: {s.best_thermal.start_utc}, {s.best_thermal.gain_m:+.0f} m in"
            f" {s.best_thermal.duration_s:.0f}s"
        )
    g = s.glide
    add(
        f"  climb time {s.climb_time_s / 60:.1f} min"
        f"   glide time {g.glide_time_s / 60:.1f} min"
    )
    add(
        f"  achieved glide ratio {_fmt(g.achieved_glide_ratio, '%.1f')}"
        f"  ({g.glide_distance_m / 1000:.2f} km over {g.glide_height_lost_m:.0f} m lost)"
    )

    # --- lift worked vs lift missed ---
    o = analysis.opportunities
    os_ = o.summary
    header("LIFT WORKED VS MISSED")
    add(
        f"  worked {os_.n_worked} encounters for {os_.height_gained_worked_m:+.0f} m"
        f"   missed {os_.n_missed} worth maybe {os_.height_missed_estimate_m:.0f} m"
    )
    if os_.n_worked + os_.n_missed:
        add(f"  conversion rate: {os_.conversion_rate:.0%} of lift touched became climb")
    for opp in o.worked[:5]:
        add(
            f"  worked  {opp.start_utc}  {opp.duration_s:3.0f}s"
            f"  +{opp.alt_change_m:4.0f} m  air +{opp.airmass_lift_ms:.2f} m/s"
            f"  turned {opp.degrees_turned:+5.0f} deg"
        )
    for opp in o.missed[:5]:
        add(
            f"  missed  {opp.start_utc}  {opp.duration_s:3.0f}s"
            f"  air +{opp.airmass_lift_ms:.2f} m/s (peak +{opp.peak_airmass_lift_ms:.2f})"
            f"  turned {opp.degrees_turned:+5.0f} deg  at {opp.alt_m:.0f} m"
        )
    if o.repeat_patches:
        add(
            f"  {len(o.repeat_patches)} patch(es) hit more than once -- repeated"
            " hits on one patch are the signal worth acting on:"
        )
        for group in o.repeat_patches[:3]:
            times = ", ".join(opp.start_utc for opp in group)
            add(f"    {len(group)} hits near {group[0].alt_m:.0f} m: {times}")

    # --- the launch-area question ---
    header("LAUNCH AREA")
    add(
        f"  {m.near_launch_s:.0f}s within {m.near_launch_radius_m:.0f} m of launch"
        f"  ({m.near_launch_first_utc} to {m.near_launch_last_utc})"
    )
    if m.alt_above_launch_at_3min_m is not None:
        add(f"  height vs launch after 3 min: {m.alt_above_launch_at_3min_m:+.0f} m")
    add(
        f"  pure glide at measured sink would have lasted"
        f" {_fmt(m.pure_glide_airtime_s / 60 if not math.isnan(m.pure_glide_airtime_s) else float('nan'))} min"
        f" vs {m.airtime_s / 60:.1f} min actual"
        f" (x{_fmt(m.airtime_vs_pure_glide_ratio, '%.2f')})"
    )
    ratio = m.track_shape.spread_along_m / max(m.track_shape.spread_across_m, 1.0)
    shape = (
        "elongated -- went down a line"
        if ratio > 2.5
        else "roundish -- stayed local, circling"
        if ratio < 1.6
        else "between the two"
    )
    add(
        f"  track shape: {m.track_shape.spread_along_m:.0f} m along axis"
        f" {m.track_shape.axis_bearing_deg:.0f} deg x"
        f" {m.track_shape.spread_across_m:.0f} m across  (ratio {ratio:.1f}, {shape})"
    )

    # --- wind ---
    header("WIND")
    if w.speed_kmh is None:
        add("  not estimable from this flight")
    else:
        add(
            f"  {w.speed_kmh:.0f} km/h from {w.from_deg:.0f} deg"
            f"   ({w.confidence} confidence, from {w.source})"
        )
        if w.n_circles == 1:
            add("  from a single circle, so there is nothing to average")
        elif w.speed_p25_kmh is not None:
            add(
                f"  middle half of {w.n_circles} circles:"
                f" {w.speed_p25_kmh:.0f}-{w.speed_p75_kmh:.0f} km/h"
                f"   directions agree {w.direction_consistency:.0%}"
            )
        if w.direction_agreement_deg is not None:
            add(
                f"  whole-flight fit says from {w.fit_from_deg:.0f} deg at"
                f" {w.fit_speed_kmh:.0f} km/h"
                f" -- {w.direction_agreement_deg:.0f} deg from the circles"
            )
            add(
                "  (that fit assumes constant airspeed, which no pilot flies,"
                " so it reads low on speed; direction is the part to trust)"
            )

    # --- per-minute table ---
    if m.per_minute:
        header("PER MINUTE SINCE TAKEOFF")
        add("  min  time      alt   dalt  vario   gs  hdg   dist")
        for row in m.per_minute:
            add(
                f"  {row.minute:3d}  {row.time_utc}  {row.alt_m:4.0f}"
                f"  {row.alt_change_m:+5.0f}  {row.avg_vario_ms:+.2f}"
                f"  {row.avg_speed_kmh:3.0f}  {row.mean_heading_deg:3.0f}"
                f"  {row.dist_from_launch_m:5.0f}"
            )

    return "\n".join(out)

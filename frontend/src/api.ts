/** Types and client for the flightdebrief API.
 *
 * Shapes mirror the dataclasses in src/flightdebrief/. Nullable fields are
 * nullable because the backend turns NaN into null: a metric that could not
 * be computed (no turns to average, no glide to measure) is absent rather
 * than zero, and the UI must show that difference.
 */

export interface FlightSummary {
  id: number
  source_file: string
  flight_date: string | null
  glider: string | null
  launch_time_utc: string | null
  launch_time_local: string | null
  airtime_s: number | null
  launch_alt_m: number | null
  landing_alt_m: number | null
  max_alt_m: number | null
  max_alt_above_launch_m: number | null
  height_lost_m: number | null
  total_climb_m: number | null
  track_length_m: number | null
  straight_line_m: number | null
  max_dist_from_launch_m: number | null
  avg_speed_kmh: number | null
  baseline_sink_ms: number | null
  achieved_glide_ratio: number | null
  climb_time_s: number | null
  glide_time_s: number | null
  n_thermals: number | null
  n_turns: number | null
  n_turns_gained: number | null
  share_of_turns_gaining: number | null
  n_lift_segments: number | null
  n_worked: number | null
  n_missed: number | null
  conversion_rate: number | null
  height_gained_worked_m: number | null
  height_missed_est_m: number | null
  alt_above_launch_3min_m: number | null
  near_launch_s: number | null
  wind_speed_kmh: number | null
  wind_from_deg: number | null
  wind_confidence: string | null
  has_barometer: number | null
  n_warnings: number | null
  /** How many evidence-linked flags fired. Null for a flight imported
   *  before flags existed — "not measured", which is not the same as zero,
   *  so the list shows a dash rather than a 0. */
  n_flags: number | null
  imported_at: string
}

export interface MinuteRow {
  minute: number
  time_utc: string
  alt_m: number
  alt_change_m: number
  avg_vario_ms: number
  avg_speed_kmh: number
  mean_heading_deg: number
  dist_from_launch_m: number
}

export interface FlightMetrics {
  airtime_s: number
  launch_time_utc: string
  landing_time_utc: string
  launch_time_local: string
  landing_time_local: string
  launch_alt_m: number
  landing_alt_m: number
  max_alt_m: number
  min_alt_m: number
  max_alt_above_launch_m: number
  height_lost_pressure_m: number
  height_lost_gnss_m: number
  total_climb_m: number
  total_descent_m: number
  avg_sink_ms: number
  max_climb_ms: number
  max_sink_ms: number
  pct_time_climbing: number
  pct_time_level: number
  pct_time_sink_worse_1_0: number
  pct_time_sink_worse_1_5: number
  track_length_m: number
  straight_line_m: number
  max_dist_from_launch_m: number
  avg_speed_kmh: number
  max_speed_kmh: number
  speed_median_kmh: number
  speed_p10_kmh: number
  speed_p90_kmh: number
  pct_straight: number
  pct_turning: number
  mean_vario_straight_ms: number | null
  mean_vario_turning_ms: number | null
  baseline_sink_ms: number | null
  near_launch_radius_m: number
  near_launch_s: number
  near_launch_first_utc: string | null
  near_launch_last_utc: string | null
  alt_above_launch_at_3min_m: number | null
  pure_glide_airtime_s: number | null
  airtime_vs_pure_glide_ratio: number | null
  track_shape: {
    axis_bearing_deg: number
    spread_along_m: number
    spread_across_m: number
  }
  per_minute: MinuteRow[]
}

export interface LiftSegment {
  start_utc: string
  start_idx: number
  end_idx: number
  duration_s: number
  gain_m: number
  peak_vario_ms: number
  avg_speed_kmh: number
  net_heading_change_deg: number
}

export interface Turn {
  start_utc: string
  start_idx: number
  end_idx: number
  duration_s: number
  degrees_turned: number
  alt_change_m: number
  avg_vario_ms: number
  mean_turn_rate_deg_s: number
  direction: 'left' | 'right'
}

export interface Thermal {
  start_utc: string
  duration_s: number
  gain_m: number
  avg_climb_ms: number
  peak_climb_ms: number
}

export interface Segments {
  lift: LiftSegment[]
  turns: Turn[]
  turn_summary: {
    n_turns: number
    n_big_circles: number
    n_gained: number
    n_lost: number
    total_gain_m: number
    total_loss_m: number
    mean_rate_gained_deg_s: number | null
    mean_rate_lost_deg_s: number | null
    share_of_turns_gaining: number | null
  }
  thermals: Thermal[]
  glide: {
    glide_time_s: number
    glide_distance_m: number
    glide_height_lost_m: number
    achieved_glide_ratio: number | null
  }
  climb_time_s: number
  best_thermal: Thermal | null
}

export interface LiftOpportunity {
  kind: 'worked' | 'missed'
  start_utc: string
  start_idx: number
  end_idx: number
  duration_s: number
  alt_m: number
  alt_change_m: number
  avg_vario_ms: number
  peak_vario_ms: number
  airmass_lift_ms: number
  peak_airmass_lift_ms: number
  degrees_turned: number
  dist_from_launch_m: number
  lat: number
  lon: number
  score: number
}

export interface Opportunities {
  summary: {
    n_worked: number
    n_missed: number
    height_gained_worked_m: number
    height_missed_estimate_m: number
    conversion_rate: number | null
    biggest_missed_score: number
    n_repeat_patches: number
  }
  baseline_sink_ms: number | null
  worked: LiftOpportunity[]
  missed: LiftOpportunity[]
  repeat_patches: LiftOpportunity[][]
}

/** One stretch of flight that triggered a flag.
 *
 * `start_idx` / `end_idx` are inclusive indices into the airborne series —
 * the same index space turns and lift encounters use, so `FlightSeries`'s
 * `source_index` maps them onto the decimated chart samples with the
 * mechanism the barograph already has.
 */
export interface FlagEvidence {
  start_idx: number
  end_idx: number
  start_utc: string
  duration_s: number
  label: string
}

/** A rule-based observation that cites the seconds that triggered it.
 *
 * `evidence` is never empty: the backend drops a flag whose rule produced
 * no pointer, because an unlinked claim is exactly what this feature exists
 * to avoid. `detail` carries what the claim does and does not mean, so it
 * is shown rather than tucked behind a tooltip.
 */
export interface Flag {
  /** Stable rule id, e.g. 'left_launch_early'. */
  rule: string
  headline: string
  detail: string
  evidence: FlagEvidence[]
}

export interface WindEstimate {
  /** Headline figures. `source` says which method produced them. */
  speed_kmh: number | null
  from_deg: number | null
  /** Centroid-drift samples: circles per turn run, minus one. */
  n_circles: number
  source: 'circle-fit' | 'circle-drift' | 'whole-flight fit' | 'none'
  confidence: 'good' | 'moderate' | 'low'
  /** Middle half of the centroid-drift estimates. Rests on no error
   *  model, which is why it is kept alongside the fitted error bar. */
  speed_p25_kmh: number | null
  speed_p75_kmh: number | null
  /** How tightly per-circle directions agree: 0 random, 1 identical. */
  direction_consistency: number | null

  /** The per-circle least-squares fit: how many circles it could use, and
   *  how many it rejected as too partial or too irregular to fit. */
  n_fit_circles: number
  n_fit_circles_rejected: number
  /** Propagated from the fit's covariance. `from_stderr_deg` is null when
   *  the drift is too small for a direction to exist — calm air has a
   *  speed but no bearing. */
  speed_stderr_kmh: number | null
  from_stderr_deg: number | null
  /** Whether the circles agree as well as they claim to. Above 1 means
   *  they scatter more, and the quoted error has been widened to say so. */
  fit_reduced_chi_square: number | null
  fit_residual_rms_m: number | null

  /** Cross-check 1: successive circle centroids, the previous headline
   *  method. Independent of the fit, so the gap is real evidence. */
  drift_speed_kmh: number | null
  drift_from_deg: number | null
  drift_agreement_deg: number | null

  /** Cross-check 2: the whole-flight airspeed fit. */
  fit_speed_kmh: number | null
  fit_from_deg: number | null
  fit_rms_ms: number | null
  direction_agreement_deg: number | null

  circle_drifts: {
    start_utc: string
    duration_s: number
    drift_kmh: number
    drift_toward_deg: number
  }[]
  circle_fits: {
    start_utc: string
    duration_s: number
    radius_m: number
    turn_rate_deg_s: number
    swept_deg: number
    drift_kmh: number
    drift_toward_deg: number
    drift_stderr_kmh: number
    residual_rms_m: number
  }[]
}

export interface Analysis {
  source_file: string
  date: string | null
  glider: string | null
  recorder: string | null
  n_fixes_total: number
  n_fixes_airborne: number
  n_lines_skipped: number
  extension_codes: string[]
  has_barometer: boolean
  /** Which altitude every vertical figure came from. Logs without a usable
   *  pressure channel fall back to GPS height, which is noisier. */
  altitude_source: 'pressure' | 'gnss'
  trim_fell_back: boolean
  warnings: string[]
  metrics: FlightMetrics
  segments: Segments
  opportunities: Opportunities
  wind: WindEstimate
  terrain: TerrainSummary
  /** Absent on a response captured before flags existed, so callers have
   *  to tolerate undefined rather than assuming an array. */
  flags?: Flag[]
}

/** Height above the ground, from an elevation model.
 *
 * Every figure here is calibrated by putting the pre-launch fixes on the
 * model's launch elevation, which absorbs the pressure datum, the
 * ellipsoid-vs-geoid difference and the model's own local error in one
 * constant. `closure_error_m` is what that calibration leaves behind at
 * touchdown, where the answer should be zero — the honest error bar.
 */
export interface TerrainSummary {
  /** 'srtm-1arcsec', or 'none' when no elevation data was available. */
  source: string
  /** Which altitude channel the heights were measured from. GNSS is
   *  preferred: pressure altitude assumes a standard atmosphere and drifts
   *  with the height lost. */
  altitude_channel: string
  /** Fraction of fixes the model covers. */
  coverage: number
  offset_m: number | null
  closure_error_m: number | null
  launch_elev_m: number | null
  landing_elev_m: number | null
  max_agl_m: number | null
  /** Lowest point over the ground, excluding the launch and the landing
   *  approach — both are zero by definition and would say nothing. */
  min_agl_m: number | null
  median_agl_m: number | null
  agl_at_3min_m: number | null
}

export interface FlightDetail extends FlightSummary {
  source_path: string
  source_available: boolean
  analysis: Analysis
}

export interface FlightSeries {
  flight_id: number
  n_fixes: number
  decimation: number
  launch_t_s: number
  elapsed_s: number[]
  alt_m: number[]
  alt_gnss_m: number[]
  /** Which channel alt_m came from: 'pressure', or 'gnss' where the log's
   *  barometer is absent or stuck. */
  altitude_source: string
  /** alt_m shifted onto the elevation model's datum, so it can be plotted
   *  against ground_elev_m on one axis. Null when there is no terrain. */
  alt_msl_m: number[] | null
  /** Ground elevation under each fix; null entries are gaps in coverage. */
  ground_elev_m: (number | null)[]
  /** Height above ground, calibrated at launch. */
  agl_m: (number | null)[]
  /** 'srtm-1arcsec', or 'none' when no elevation data was available. */
  terrain_source: string
  /** Height above ground at touchdown, which should be near zero — the
   *  independent check on the calibration. Null if not measurable. */
  terrain_closure_m: number | null
  vario_ms: number[]
  speed_kmh: number[]
  turn_rate_deg_s: number[]
  lat: number[]
  lon: number[]
  source_index: number[]
}

export interface TrendMetric {
  label: string
  unit: string
  better: 'higher' | 'lower'
  /** Display precision, declared by the backend rather than guessed from
   *  the unit — a unitless metric still needs decimals. */
  digits: number
}

export interface Trends {
  metrics: Record<string, TrendMetric>
  flights: (Record<string, number | string | null> & {
    id: number
    source_file: string
    flight_date: string | null
    launch_time_local: string | null
  })[]
}

export interface HeatCell {
  lat: number
  lon: number
  lat_min: number
  lat_max: number
  lon_min: number
  lon_max: number
  mean_lift_ms: number
  best_lift_ms: number
  seconds: number
  /** How many separate flights visited — the confidence signal. */
  n_flights: number
  mean_alt_m: number
  /** Height above the ground in this square, null where no elevation data
   *  covers it. Null and not zero — zero would read as ground level. */
  mean_agl_m: number | null
}

/** Which height band a lift map describes. A square is not one place: a
 *  trigger worked low over a spur and a thermal crossed 400 m higher share
 *  coordinates and give opposite advice. `all` mixes the heights, and
 *  `unknown` is the fixes with no elevation data under them. */
export type HeightBand = 'all' | 'low' | 'mid' | 'high' | 'unknown'

export interface ClimbStart {
  lat: number
  lon: number
  alt_m: number
  gain_m: number
  flight_date: string | null
  start_utc: string
}

export interface Heatmap {
  cells: HeatCell[]
  climb_starts: ClimbStart[]
  cell_m: number
  min_flights: number
  n_flights: number
  n_samples: number
  total_hours: number
  n_cells_below_threshold: number
  /** Colour scales centre here, not on zero — see the backend module. With
   *  a height band selected this is that band's median, because the
   *  comparison class has to match what is on screen. */
  median_lift_ms: number
  /** The same figure over every pooled sample, band filter and all. Kept
   *  alongside so the shift a band causes is visible rather than hidden. */
  site_median_lift_ms: number
  /** Flights in the logbook, against `n_flights` which counts only those
   *  that contributed to the band shown. An empty band and an empty
   *  logbook need different words. */
  site_n_flights: number
  band: HeightBand
  /** Samples closer than this to the ground are in no band at all. */
  min_agl_m: number
  low_band_top_m: number
  mid_band_top_m: number
  seconds_below_floor: number
  /** Fixes with no elevation data. They are in `all` and in `unknown` and
   *  in no height band, so a thin band may be thin for this reason. */
  n_samples_no_agl: number
  warnings: string[]
  bounds: {
    lat_min: number
    lat_max: number
    lon_min: number
    lon_max: number
  } | null
}

/** Sink against airspeed, from flights flown in still air.
 *
 * Nullable in more places than most of this file, and deliberately. A flight
 * with no complete 360 in it measures sink but cannot measure airspeed, so
 * `airspeed_kmh` is null rather than quietly holding a ground speed; a
 * single glide at one trim setting has no slope, so `slope` is null and
 * `slope_refused_because` says why. Each null is a thing the data could not
 * establish, and the view has to render that rather than a zero.
 */
export interface PolarPoint {
  airspeed_kmh: number | null
  airspeed_stderr_kmh: number | null
  sink_ms: number
  /** Statistical only. The airmass systematic on the pooled result is the
   *  larger term by several times, and both belong on screen. */
  sink_stderr_ms: number
  glide_ratio: number | null
  n_segments: number
  total_duration_s: number
  mean_alt_m: number
  airspeed_sea_level_kmh: number | null
  sink_sea_level_ms: number
  /** Pilot-declared, never measured from the log. Shown wherever the point
   *  is, because a sink rate read at the wrong load is just wrong. */
  at_weight_kg: number
}

export interface PolarFlight {
  flight_id: number
  source_file: string
  flight_date: string | null
  launch_time_local: string | null
  airtime_s: number
  is_calm: boolean
  vario_iqr_ms: number
  best_sustained_lift_ms: number
  n_thermals: number
  /** Empty when calm; otherwise what disqualified the day. */
  reasons: string[]
  point: PolarPoint | null
  wind_kmh: number | null
  n_circles: number
  n_segments: number
}

export interface Polar {
  flights: PolarFlight[]
  n_flights: number
  n_calm: number
  points: PolarPoint[]
  best_point: PolarPoint | null
  best_point_file: string | null
  sink_range_ms: [number, number] | null
  airmass_systematic_ms: number | null
  at_weight_kg: number
  wing_loading_kg_m2: number | null
  /** What a flight would have to look like to produce a point. Shown when
   *  there are none, instead of an empty chart. */
  required: string
  warnings: string[]
}

export interface ImportResult {
  imported: { id: number; file: string; created: boolean }[]
  failed: { file: string; error: string }[]
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
    this.name = 'ApiError'
  }
}

/** A human-readable message for anything thrown, never an empty string.
 *  Views test this for truthiness to decide whether to show an error. */
export function errorMessage(err: unknown): string {
  if (err instanceof Error && err.message) return err.message
  const text = String(err)
  return text && text !== '[object Object]' ? text : 'Unexpected error'
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, init)
  if (!response.ok) {
    let detail = ''
    try {
      const body = await response.json()
      detail = body.detail ?? ''
    } catch {
      // Not JSON; fall through to the status text.
    }
    // Never leave this empty: callers test the message for truthiness to
    // decide whether to render an error, so a blank one would show a
    // perpetual loading state instead of the failure.
    const message =
      detail || response.statusText || `Request to ${path} failed (${response.status})`
    throw new ApiError(response.status, message)
  }
  return response.json() as Promise<T>
}

export const api = {
  health: () =>
    request<{ status: string; flights: number; db: string; igc_dir: string }>(
      '/health',
    ),
  flights: () => request<FlightSummary[]>('/flights'),
  flight: (id: number) => request<FlightDetail>(`/flights/${id}`),
  series: (id: number, maxPoints = 4000) =>
    request<FlightSeries>(`/flights/${id}/series?max_points=${maxPoints}`),
  trends: () => request<Trends>('/trends'),
  heatmap: (cellM: number, minFlights: number, band: HeightBand = 'all') =>
    request<Heatmap>(
      `/heatmap?cell_m=${cellM}&min_flights=${minFlights}&band=${band}`,
    ),
  polar: () => request<Polar>('/polar'),
  importFlights: (path?: string) =>
    request<ImportResult>(
      `/import${path ? `?path=${encodeURIComponent(path)}` : ''}`,
      { method: 'POST' },
    ),
  deleteFlight: (id: number) =>
    request<{ deleted: number }>(`/flights/${id}`, { method: 'DELETE' }),
  config: () => request<Record<string, number | boolean>>('/config'),
}

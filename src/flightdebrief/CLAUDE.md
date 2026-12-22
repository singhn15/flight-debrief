# Backend reference (`src/flightdebrief/`)

Loaded when you work in this directory. The root `CLAUDE.md` has the architecture, the cross-cutting
conventions (referred to below as "root convention N") and the working agreements; this file has the module
reference, the config numbers, the API, and the known issues. Numbers quoted from the pilot's logs were
measured on the 28-flight logbook of Dec 2026 (it has since grown to 33). The code comments hold the
per-function reasoning; this is the distilled version.

## Backend modules

### parser.py
- `parse_igc` -> `Flight`. Malformed B records are counted (`n_lines_skipped`) and skipped; it
  raises `ValueError` only when too few usable fixes remain. A line shorter than the full
  extension width but at least 35 chars is still a usable fix (both prototypes wrongly dropped
  those). A dropped GSP/HDT field must not cost the position recorded in the same second.
- Lat is `DDMMmmm`, lon `DDDMMmmm` (thousandths of a minute) -> signed decimal degrees.
  `parse_i_record` returns `[]` for a malformed I record rather than raising.
- Midnight rollover: adds 86400 s whenever the clock steps backwards so `t_s` stays monotonic.
- `FixSeries` is a **dataclass of numpy arrays** (`t_s` int64, `lat`, `lon`, `pressure_alt_m`,
  `gnss_alt_m`, `gsp_kmh`, `hdt_deg`; GSP/HDT are NaN when absent). `.slice(start, stop)` is
  **inclusive on both ends**. `Fix` exists only so one line can be decoded in isolation.
- `has_real_barometer`: false when pressure altitude mirrors GNSS (`allclose`, atol 1 m) or has
  std <= 1. Real case: seven logs from the first (May) batch write a constant 0 for pressure
  altitude while still claiming `HFPRSVARIO:Internal` (a phone with no barometer).
  `glider_type`/`recorder_type` read headers; the log says only "Ozone/Geo 6", no size.

### geo.py
`haversine`, `bearing`, `signed_heading_delta` (wraps to [-180, 180); an exact 180 reversal is
genuinely ambiguous and resolves to -180, **pinned by a test**), `local_xy` (equirectangular
projection for circle/axis geometry only, never for distances).

### series.py
`compute_series` -> `DerivedSeries` (`dt_s`, `step_dist_m`, `speed_ms`, `vario_ms`,
`alt_smooth_m`, `heading_deg`, `turn_rate_deg_s`; index 0 of every rate is 0).
- Vario is **two-stage**: smooth altitude, difference, smooth the rate (raw 1 Hz altitude
  differenced directly is very noisy). Windows in `Config` (`vario_smoothing_window_1/2`).
- Heading is the bearing between consecutive fixes; a stationary pair carries the previous
  heading forward so turn rate does not spike. Turn rate is heading change over
  `turn_rate_window_s` (6 s), signed (+ = clockwise/right).
- `smooth()` is a centred moving average whose window shrinks at the edges (cumulative-sum
  implementation). `total_degrees_turned` is the signed heading sum the turn detector gates on.

### trim.py
Launch = first fix whose smoothed speed exceeds 2.0 m/s **and** which keeps moving over a 15 s
sustain window (60% of samples above 1.0 m/s), guarding against walking on launch or a GPS
spike. Landing = last fix above 1.5 m/s. A degenerate window falls back to the whole file with
`trim_fell_back = True` and a warning, rather than reporting metrics over five fixes.

### metrics.py
- `FlightMetrics`: timing (UTC and Nepal local), altitude (max, launch/landing,
  `max_alt_above_launch_m`, `height_lost_pressure_m` and `_gnss_m`), vario extremes and
  time-in-band shares, distances/speeds (max speed is the 98th percentile to reject spikes),
  `pct_straight`/`pct_turning` and mean vario in each, launch-area behaviour
  (`near_launch_s`, `alt_above_launch_at_3min_m`), `pure_glide_airtime_s` and
  `airtime_vs_pure_glide_ratio`, `track_shape`, and `per_minute`.
- **`baseline_sink_ms` = median vario over straight-flight samples** (turn rate < 8 deg/s). It
  replaced the prototype's hardcoded 1.1 m/s still-air sink, so the "pure glide would have
  lasted" comparison reflects this wing and load. It is **not a polar**: it includes whatever
  the air did, biased optimistic on thermic days (ranges -0.29 m/s on the boomiest day to -1.31
  on the calmest). Everything air-relative (opportunities, flags, lift map) subtracts it.
- Per-minute table buckets by minutes since takeoff, not UTC clock minute (the prototype left
  partial buckets at both ends).
- `track_shape`: principal-axis fit; elongated = flew a line, roundish = stayed local. On this
  pilot's logs the three longest flights are the three roundest. (The UI explains it as such;
  an earlier "track shape" label confused the pilot.)

### segments.py
- Lift segment: vario above 0.3 m/s for at least 8 s; carries `net_heading_change_deg` (small =
  flew straight through it).
- Turn: continuous same-direction turning above 4 deg/s totalling at least 150 deg; "big
  circle" at 300 deg. `summarize_turns` splits turns into gained/lost height; a turn that
  exactly broke even counts as lost, and entry/exit drift is included in the altitude delta
  (a known prototype weakness kept on purpose; documented, tolerated).
- Thermal: climbing run with at least 15 m gain and 20 s (vario band +-0.25 m/s), deliberately
  conservative. **Achieved glide ratio** = glide distance / height lost through real air, so it
  reads below the wing's polar.

### opportunities.py
`air-relative lift = vario - baseline_sink`. **Missed** (UI wording: "flown through") =
straight flight with air-relative lift above 0.6 m/s for at least 6 s. **Worked** = circling
that actually gained at least 8 m. `conversion_rate` = share of rising air touched that became
climb (the headline). `cluster_repeat_encounters` groups encounters within 300 m into
`repeat_patches` (groups of 2+, largest first). "Possible gain" is an **upper bound** (assumes
the lift would have sustained a full climb). Positions are carried so the UI can mark
encounters without re-deriving anything. Both sides are estimates, not measurements.

### terrain.py (height above ground)
Why it exists: IGC has no AGL field (a logger has no terrain database). It is reconstructed from
SRTM 1-arc-second tiles from the public `elevation-tiles-prod` **skadi** bucket (one degree
square, 3601x3601 big-endian int16, row 0 = northern edge, gzipped). Chosen over Copernicus COG
(needs rasterio/GDAL) and terrarium PNG (needs an image decoder plus mercator reprojection).
- `ElevationModel`: disk cache (atomic `.part` rename; a corrupt cached tile is deleted and
  refetched), in-memory decoded tiles, bilinear `sample()` (NaN for voids / missing tiles /
  no-position fixes; far-edge indices clamp). 404 means ocean or outside 60N-56S coverage.
  `ElevationModel.from_grids({(lat, lon): array})` builds an offline model for tests.
- **`profile(fixes, model)`** takes the WHOLE fix series. It shifts altitude by one constant
  (`offset_m`, the median over the first 10 s of `ground - alt`) so the pre-launch fixes sit on
  the model's launch elevation. That absorbs the pressure datum, the WGS84-vs-geoid
  difference, device bias and the model's local error (about +55 m near Pokhara; the model
  reads 825 vs 827 m at the airport but is tens of metres out on slopes and averages summits
  down by hundreds of metres). **Closure** = median AGL over the last 10 s, which should be near
  zero and is reported, not corrected (root convention 10). Across 28 flights: median -0.3 m,
  absolute median 7.3 m.
- `choose_altitude`: GNSS if usable (std > 1 m), else pressure. This is the opposite of the
  channel the rest of the pipeline uses, deliberately (root convention 8). Evidence: calibrated at
  launch, the barometric channel closed ~44 m out at landing and GNSS ~7 m; solving the
  barometric residual back for temperature gave a median 23.6 C at the valley floor (a real
  Pokhara winter afternoon), so the cause is the standard-atmosphere assumption.
- Warnings: log appears to start in the air (no ground time, or the calibration window moved
  more than 80 m), closure beyond 50 m, coverage under 99%.
- `summarise()` -> `TerrainSummary` (JSON-safe scalars: source, channel, coverage, offset,
  closure, launch/landing elevation, max/min/median AGL, AGL at 3 min). **`min_agl_m` excludes
  the first 30 s and anything within 300 m of the landing** (launch is zero by construction and
  landing is zero by physics, so a plain minimum is ~0 for every flight) and is taken over a
  **9 s rolling median**: one bad 30 m cell once read 61 m high and masqueraded as a low pass.
  Cut by time at the start and by distance at the end on purpose: low ridge flight near launch
  is real signal.
- Real case: the 13 May log ends airborne (still sinking at 2 m/s, 51 m up), so its +60 m
  closure is correct, not a bug.

### wind.py
Three methods that check each other; `WindEstimate.source` is `'circle-fit'`,
`'circle-drift'`, `'whole-flight fit'` or `'none'`, and nothing else in the object changes
meaning with it. `confidence` is `'good'|'moderate'|'low'`.
1. **Per-circle least-squares fit (headline).** Over one circle the track is a circle of
   unknown centre and radius translated at constant drift. With rotation rate `w` fixed the
   model `x = cx + dx*t + A sin(wt) + B cos(wt)`, `y = cy + dy*t + A cos(wt) - B sin(wt)` is
   linear in (cx, cy, dx, dy, A, B); sharing A and B between rows is what makes it a circle
   rather than an ellipse. Only `w` is searched (coarse scan then golden section, signed by
   turn direction; bracket 0.55-1.70 times 2pi/span; a solution pinned to the bracket is a failed
   fit). Needs ONE circle; covariance falls out of the normal equations (including the
   omega column, with column normalisation before inversion). Radius = hypot(A, B).
2. **Successive circle centroids (kept unchanged as the independent cross-check).** Differences
   whole-circle centres; needs two full circles in one turn run, so it is silent on some flights.
   Its headline is a median of per-pair magnitudes, which is biased upward in light air; that
   explains the worst disagreement (centroid 5.7 vs fit 2.7 km/h on one flight). Kept as is
   rather than "fixed".
3. **Whole-flight airspeed grid search** (wind that makes airspeed most constant). Weakest: it
   assumes constant airspeed, reads ~2 km/h high. Its "fitted airspeed" byproduct was removed
   (it only reported trim speed, sd 0.71 km/h).
- **The semicircle bug (never reintroduce).** Comparing the first and second halves of a turn
  run measures semicircle geometry: opposing semicircle centroids sit ~1.27 radii apart whatever
  the wind does, inventing ~19 km/h out of still air. Always use whole 360 deg windows. An earlier
  claim that the grid search "reads low" was the reverse: the old centroid method read high.
- **Gates** (`wind_fit_*` in config): at least 12 fixes; **swept angle at least 330 deg**, measured
  from the fitted rotation rate times the span, not summed GPS bearings (a partial arc aliases
  circle geometry onto drift: a +-20% breathing radius reads a true 4.0 m/s as 2.4 low over half
  a turn, 0.08 low over a full one, a bias no error bar absorbs); radius 10-150 m; residual RMS
  under 10 m; residual floored at 1 m in the covariance (a below-GPS-noise residual means
  smoothed or synthetic positions, and would claim zero error).
- **Error model.** Formal covariance x **4.5** (`wind_fit_stderr_inflation`: GPS error is
  autocorrelated and the radius wanders; synthetic AR(1) needs 2.8x, breathing radius 2.5x, real
  same-turn-run circle pairs 4.3-5.1x). Circles are combined by inverse-variance weighting and
  the quoted error is widened by sqrt(reduced chi-square) when circles scatter more than they
  claim (one-way only). Direction error is `None` when drift is too small for a bearing to exist.
- **Confidence** from signal-to-noise on the drift vector: good needs snr >= 4 **and** at least 3
  circles; moderate snr >= 2; else low.
- **The sharpest real-data check: wind has no handedness, circle geometry does.** Across 160
  right-hand and 124 left-hand fitted circles the mean right-minus-left drift is +0.26 m/s east
  (t=0.85), +0.11 north (t=0.94); the semicircle bug would show 5.3 m/s. Enforced in
  `tests/golden/test_wind_methods.py`.
- Coverage: 20 of 28 flights with centroids alone, 26 with the fit; the two it cannot reach
  never complete a circle and fall back to the whole-flight fit at low confidence.
- `_split_into_circles` cuts on **cumulative |heading change|**, which an S-turn inflates, so
  its "full circles" have a net sweep of only 213-406 deg (median 347). The centroid method
  therefore also differences partially-swept circles. Known, unfixed (see Known issues below).

### polar.py (calm-air polar)
Ozone publishes no polar for the Geo 6. A polar is sink vs **airspeed**; the log has ground
speed. Three separate questions, kept separate because conflating any two produces a
plausible-looking wrong polar:
1. **Was the air still?** `assess_airmass` -> `AirmassCalm`, from the vario distribution, not the
   pilot's recollection ("I found no lift" is not "the air was still"). Four gates: vario IQR
   <= 0.80 m/s (thermic days 0.91-1.57, the four calm ones 0.43-0.74; the bar sits in the gap),
   best 30 s-averaged lift <= 0.30 m/s, height regained <= 5% of height lost, and no thermals.
   It rules out *convection* (variance). It **cannot rule out a uniformly rising/sinking
   airmass** (a constant shifts every sample and changes no spread); that is bounded
   empirically by cross-flight scatter in `pool_polar`.
2. **What was the airspeed?** On one straight glide airspeed and along-track wind are
   inseparable; several headings in the same air break the degeneracy. `wind_from_turn_circles`
   fits a circle (Kasa algebraic form) to the **per-fix ground-velocity vectors** through each
   *complete* (>= 360 deg) turn: centre = wind, radius = airspeed. Reports the design-matrix
   condition number (full turn ~7-10; a 170 deg arc 13-20, untrustworthy). Deliberately separate
   from `wind.py` (that fits positions; this fits velocities and needs the airspeed).
3. **Which seconds are on the polar?** Only straight, steady ones (`find_glide_segments`): at
   least 20 s, altitude RMS residual from its own line <= 1.5 m (1 m quantisation alone gives
   ~0.3; calm segments sit 0.55-0.67), speed sd <= 6 km/h, not climbing. Sink is the
   least-squares slope of altitude vs time, not the mean smoothed vario. A banked wing is loaded
   by ~1/cos(bank) and flies off the straight polar, so **turns feed the wind fit and nothing
   else; straight segments feed sink and nothing else**.
- Output: one duration-weighted `PolarPoint` per flight (one straight glide at one trim is one
  point, not a curve). A slope is offered only if `speed_spread > 2*|wind|` (swinging heading
  through 180 deg in wind w manufactures 2|w| of apparent airspeed range) and is refused as
  implausible beyond 0.15 m/s per km/h (real polars are 0.02-0.05).
- **Weight:** `all_up_weight_kg = 100.0` is **pilot-declared** (no IGC field carries it) and
  travels with every figure. `sink_at_weight(sink, measured, target) = sink * sqrt(target /
  measured)`; the wing area cancels, so the unknown Geo 6 size does not block re-weighting.
  `wing_area_m2` stays `None` unless supplied; never guess it. Figures are also reported
  reduced to sea level (`sea_level_factor`, ISA; both axes scale with sqrt(1/rho), glide ratio
  unchanged).
- `pool_polar` runs the detector over **every** flight and keeps the rejections: a detector that
  finds calm air on a boomy day is broken, so the rejections are the evidence. The headline
  point is the calm flight with the least lift that also measured an airspeed. The pooled
  **airmass systematic** (spread between calm flights, which in still air would agree) is the
  dominant error: ~0.24 m/s vs ~0.09 statistical. Direction of residual bias: the wing most likely
  sinks slightly *faster* than measured. `pool_polar` imports `analysis`/`store` lazily to avoid
  an import cycle (`analysis` imports `polar`).
- Result on the 28-flight logbook: one defensible point, 9 Nov: -1.30 +- 0.25 m/s at 34.9 +- 1.3
  km/h (glide 7.42) at 100 kg; wind there 6.47 +- 0.69 km/h from 117 deg. The detector rejects all
  19 flights containing thermals. Four flights qualified; they read -1.34 to -0.83.

### flags.py (evidence-linked flags)
Observations that **cite the seconds that triggered them**. `Flag` = `rule` (stable id),
`headline`, `detail` (what the claim does and does not mean), `evidence: list[FlagEvidence]`
(`start_idx`, `end_idx` airborne-series indices, `start_utc`, `duration_s`, `label`). **A flag with
no evidence is dropped by `compute_flags`**; an unlinked claim is exactly what the feature exists
to avoid. Rules run in a fixed order (stable snapshots/UI). They compose existing turns,
opportunities and baseline sink; never re-derive.
- `left_launch_early`: outside `near_launch_radius_m` (600 m) within 180 s of takeoff, **never came
  back** (the last outbound crossing is the one that sticks), and never more than 25 m above
  launch. Fires on 17/28 (61%) and is kept: 180 s is the same window as
  `alt_above_launch_at_3min_m`, so tuning it for a prettier rate would put two figures on one page
  measuring different things.
- `turns_started_in_sink`: entered after the prior 6 s of air sinking more than 0.3 m/s worse than
  baseline, and lost height. Needs **at least 3 entries AND at least 20% of turns** (a raw count
  scales with airtime: it would flag a 96-minute flight and miss a 12-minute sledder doing it a
  third of the time). Fires on 5/28 (18%). Worst entry listed first. Claims repetition only.
- `strong_lift_flown_through`: a missed encounter of >= 1.5 m/s for >= 10 s (the 0.6/6 s bar clears
  on 26/28 flights, a running commentary). 6/28 (21%). One occurrence is itself the finding.
- Wording never claims a mistake. A flag that fires on every flight is a label, not an observation;
  the firing rate is the acceptance test for a threshold.

### heatmap.py (lift map)
Pools air-relative lift across flights onto a grid (default 150 m cells, confidence bar 3
flights; API clamps cells to 50-1000 m, flights to 1-50). **Confidence = how many separate
flights visited a cell**, not how many samples: 300 samples from one flight is one thermal on one
day.
- `PooledSamples` (expensive: re-analyses every IGC) holds flat arrays incl. `agl` (NaN when no
  elevation); `build_grid` is the cheap re-bin. `collect_samples` uses one cache-only
  `ElevationModel` for the whole pass.
- **Height bands** (`all`, `low`, `mid`, `high`, `unknown`): a cell's identity includes height
  above ground (a trigger worked 80 m over a spur and a thermal crossed 400 m higher share
  coordinates and give opposite advice). Boundaries at 100 m and 200 m, chosen from where the time
  is (29/43/24% of airborne time; AGL median 133 m, p95 359 m, max 549 m), not equal widths (150 m
  slices leave the upper bands with 0-1 squares). Medians rise monotonically with height on this
  logbook (+0.06, +0.23, +0.31 m/s) and 83 of 281 squares appear in more than one band.
- **Clearance floor** `lift_map_min_agl_m = 30` m (one SRTM post: below it the model's vertical
  error equals the height; also launch ground-run, landing flare, takeoff-lip rotor). Effect:
  the **lakeside landing field** (10 flights end there) read +0.56 m/s (best lift on the map) and
  inverts to -0.70 with the floor (unchanged after five more flights were added); the takeoff-lip
  square (+0.5) falls below the 3-flight bar and drops off the map. **The flare effect is field-specific,
  not universal:** the west landing field (28.234, 83.906; now the most-used, all five Dec flights
  landed there) reads -0.06 -> +0.20, no inversion. Cost: where SRTM reads high on a sharp ridge
  crest, real low flight looks like ground contact and drops out.
- **`GridFrame` is derived from the WHOLE pooled set**, never the selected band. Deriving it from
  the subset slides the lattice per band, which once showed every square in exactly one band (a
  too-clean split that was two misaligned grids). Regression-tested.
- Colour scales centre on the **median** (of the selected band), not zero: pilots spend time
  circling in lift so the pooled median is positive and a zero midpoint paints everything as lift.
  `site_median_lift_ms` keeps the unfiltered figure. `site_n_flights` (logbook total) vs
  `n_flights` (flights in this band) distinguish "empty band" from "empty logbook". An empty band
  returns an empty map, never another band's data. `unknown` holds samples with no elevation so a
  cold cache does not make flights vanish.
- Limits to state when presenting it: it only knows where the pilot flew (empty = never visited,
  and pilots fly where they expect lift); it maps where thermals were *contacted*, downwind of the
  trigger. `ranked()` floats thin cells without a higher `min_flights`.

### store.py
- Schema: `flights` table with headline metrics as **columns** (what the list/trends query),
  terrain columns, `n_flags`, and `analysis_json` (the full analysis). `content_hash` (SHA-256 of the
  file) is UNIQUE: re-import updates the row, a renamed file is recognised.
- **`SCHEMA_VERSION` + `MIGRATIONS`**: a fresh DB is built from `SCHEMA`; an existing one runs every
  migration above its recorded version. v2 added terrain columns, v3 `n_flags`. Added columns stay
  NULL for old rows until re-import: NULL = "not measured", deliberately not backfilled to 0 (a
  zero is indistinguishable from "genuinely none"). Parallel branches both bump the version;
  reconcile by hand.
- `resolve_source` tries the stored absolute path, then `FLIGHTDEBRIEF_IGC_DIR` by filename; `None`
  lets callers fall back to stored analysis.
- `TREND_METRICS`: airtime, max height above launch, total climb, share of turns gaining,
  conversion rate, achieved glide ratio, baseline sink, track length, height at 3 min. Each declares
  `digits` (display precision: glide ratio needs decimals; inferring from unit rendered "9").
  `n_missed` was **dropped**: a raw count rises with airtime, which read as a worsening trend.
  Metrics must be comparable between a 16-minute and a 96-minute flight.

### report.py, cli.py, config.py
`report.to_dict` serialises an `Analysis`, excluding `flight`, `airborne_fixes`, `airborne_series`,
`trim`, `terrain_profile` (megabytes of arrays). `cli.py` is serve + import. `config.py` is the next section.

## Config thresholds (the numbers and why)

| Group | Fields | Provenance |
|---|---|---|
| Launch/landing | speed 2.0 / 1.5 m/s, sustain 15 s / 60% / 1.0 m/s | prototype, Spec side |
| Turns / lift | turn 4 deg/s, min 150 deg, big circle 300; lift 0.3 m/s for 8 s | prototype (unified the brief's 3 vs 4 deg/s inconsistency) |
| Thermals | band 0.25, gain 15 m, 20 s | conservative so bumps are not counted |
| Baseline | straight gate 8 deg/s | deliberately looser than the 4 deg/s turn gate |
| Opportunities | missed margin 0.6 m/s / 6 s; worked gain 8 m; repeat radius 300 m | prototype `missed_thermals.py` |
| Flags | 180 s, 25 m; 6 s, 0.3 m/s; count 3, share 0.20; 1.5 m/s, 10 s | **measured on the logbook**; rates recorded beside each |
| Wind fit | see `wind.py` above | measured; `test_wind_methods.py` fails if inflation drifts |
| Polar | weight 100 kg; IQR 0.80; lift 0.30 over 30 s; regain 5%; circle 360; glide 20 s / 1.5 m / 6 km/h | measured; IQR bar sits in a gap |
| Terrain | landing radius 300 m; skip first 30 s; median window 9 s | `terrain.py` above |
| Lift map | floor 30 m; bands 100 / 200 m | one SRTM post; time-weighted |
| Misc | near-launch radius 600 m; UTC offset 5.75 | site |

Defaults are what the golden files were frozen against; changing one moves every metric.

## API (`/api`, `web/api.py`)

| Route | Notes |
|---|---|
| `GET /health`, `GET /config` | config = thresholds in force, so the UI can show what a number means |
| `GET /flights`, `GET /flights/{id}` | list excludes the JSON blob; detail adds `analysis` and `source_available` |
| `GET /flights/{id}/series?max_points=4000` | re-parsed; see below; 409 if the IGC file is gone |
| `GET /heatmap?cell_m&min_flights&band` | cached pooled samples; **422 on an unknown band** (a misspelt band has no nearest sensible answer, and silently serving `all` would look like the filter did nothing) |
| `GET /polar` | pooled polar incl. rejected flights; cached |
| `GET /trends` | metric definitions + per-flight series, oldest first |
| `POST /import?path=` | idempotent; no path scans the IGC dir |
| `DELETE /flights/{id}`, `GET /analyze?path=` | delete; analyse without storing |

`/series` returns `elapsed_s`, `alt_m` (the **chosen** channel), `alt_gnss_m`, `altitude_source`,
`vario_ms`, `speed_kmh`, `turn_rate_deg_s`, `lat`, `lon`, `source_index`, and terrain:
`ground_elev_m`, `agl_m` (null entries = coverage gaps), `terrain_source` (`'none'` when absent),
`terrain_closure_m`, and `alt_msl_m` (altitude shifted onto the elevation datum so it plots against
`ground_elev_m` on one axis; the raw `alt_m` cannot, it is tens of metres off). Decimation keeps the
**extreme** vario in each bucket so a brief climb survives. Serving: hashed assets cached forever;
`index.html` is `no-cache, no-store` (a stale shell loads a stale bundle that looks exactly like an
already-fixed bug); unknown paths fall back to `index.html` so hash routes survive reload.

## Known issues, open questions, roadmap

1. **Two single-circle wind fits exist and are not reconciled.** `wind.py` fits circles to
   *positions* (headline); `polar.py` fits to *ground-velocity vectors* (needed for airspeed). On 9 Nov
   they agree in speed (5.9 +-0.7 vs 6.5 +-0.7 km/h) but differ in direction (074 vs 117 deg), and neither
   is checked against the other across the logbook. One should win.
2. `wind._split_into_circles` cuts on cumulative |heading change| (S-turns inflate it), so the older
   centroid method differences partially-swept circles. Out of scope so far; fixing moves numbers.
3. Wind confidence labels moved **up** on 23 of 28 flights when the fit landed (the question changed
   from "do per-circle bearings agree" to "is the vector resolved against its own error"). Every
   change being upward deserves scepticism; `speed_stderr_kmh` (0.5-2.0 km/h) is the honest
   discriminator, the 3-way label is coarse.
4. One flight (2026-11-25) has fit 2.7 vs centroid 5.7 km/h; a Monte Carlo reproduces it from one true
   wind, but two of three cross-flight predictions of that hypothesis failed, so it explains that
   flight, not the pattern.
5. Caches in `api.py` are keyed on flight count (root `CLAUDE.md`, Architecture). Restart after threshold changes.
6. Lift-map floor drops genuine low ridge flight where SRTM reads high (a ridge square flown on 13
   flights vanished). The `unknown` band is only covered by synthetic tests (all real flights have
   coverage).
7. The polar has **one defensible point**. A curve needs a deliberate test flight in smooth air: several
   steady glides at different speeds, with at least one full 360 in the same air so airspeed can be
   measured. Wing size (area) is unknown; only the weight (100 kg, declared) is, which is all
   re-weighting needs.
8. README drift: its "Altitude" design note says GPS altitude is never mixed with pressure altitude
   (terrain now uses GNSS for absolute height), and its Layout block omits `terrain.py`/`flags.py`.
   This file is authoritative where they differ.
9. Roadmap otherwise: terrain-aware lift map, evidence-linked flags, per-circle wind and the calm-air
   polar are all done. Anything new should be argued from the logbook's own data.

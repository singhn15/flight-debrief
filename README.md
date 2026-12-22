# flight-debrief

Paragliding flight-log analysis for IGC files from the Gaggle app. Answers
four questions about a flight: how long and how high, where the height went,
how much lift was found, and how much of that lift became climb.

A tool for self-review and tracking progress across flights — not
competition scoring. Nothing here is IGC-validated or signed. Defaults are
tuned for a low-B wing (Ozone Geo 6) in Himalayan conditions, and every
threshold is configurable.

## The web app

```bash
uv sync --extra web                 # install, including the server
cd frontend && npm install && npm run build && cd ..
uv run flightdebrief import raw-igc/
uv run flightdebrief serve          # http://127.0.0.1:8000
```

Five views: a sortable logbook, a per-flight page with a barograph and a
vario-coloured track map, trends across flights, a lift map pooling
every flight, and the measured polar. Hovering the barograph
moves a marker along the track, and the lift tables highlight on the chart.

For frontend development, run the API and Vite side by side — the dev server
proxies `/api` through, so both hot-reload:

```bash
uv run flightdebrief serve          # terminal 1
cd frontend && npm run dev          # terminal 2, http://localhost:5173
```

## The CLI

Two commands. Everything you read lives in the web app.

```bash
uv run flightdebrief serve           # run the web app (Ctrl+C to stop)
uv run flightdebrief import raw-igc/ # analyse flights and store them
```

`import` is also available from the web app's "Scan for new flights"
button; it stays on the command line for bootstrapping a logbook before a
browser is open, and because it is the piece worth putting in a script.

The CLI used to carry text versions of the flight report, the logbook, the
trends and the lift map. That meant two renderers for every view and two
places a number could be formatted differently — the glide-ratio precision
bug lived in exactly that gap. One interface now.

## Configuration

Everything is environment-driven, so the same code runs locally or deployed:

| Variable | Default | What it sets |
|---|---|---|
| `FLIGHTDEBRIEF_DB` | `./flights.db` | SQLite database path |
| `FLIGHTDEBRIEF_IGC_DIR` | `./raw-igc` | where IGC files are looked up |
| `FLIGHTDEBRIEF_CONFIG` | — | TOML overriding analysis thresholds |
| `FLIGHTDEBRIEF_FRONTEND` | `frontend/dist` | built frontend to serve |
| `FLIGHTDEBRIEF_CORS` | — | extra allowed origins, comma-separated |

### Overriding thresholds

Any field of `Config` (`src/flightdebrief/config.py`) can be overridden from
a TOML file. Unknown field names are an error rather than being silently
ignored, so a typo can't make you think a sweep took effect.

```toml
# my.toml
turn_rate_threshold_deg_s = 6.0
lift_segment_min_duration_s = 12.0
```

## What it computes

| Area | Figures |
|---|---|
| Flight | airtime, launch/landing time and altitude (UTC and Nepal local), height lost on pressure *and* GPS altitude, distances, ground-speed percentiles |
| Vario | climb/sink extremes, time-in-band shares, straight vs turning mean vario, measured neutral-glide sink |
| Lift | every sustained lift segment with its gain, peak, and net heading change — a small heading change means the lift was flown straight through |
| Turns | every turn over 150°, split into those that gained and those that lost height, plus the share that gained (the progress marker) |
| Thermals & glides | thermals cleared of the gain/duration gates, climb vs glide time, achieved glide ratio through real air |
| Launch area | time spent near launch, height relative to launch at 3 minutes, actual airtime against a pure glide at the measured sink rate |
| Wind | fitted to each circle individually, with a standard error on both speed and direction, plus two independent cross-checks (successive circle centres, and a whole-flight airspeed fit) |
| Lift opportunities | every encounter with rising air, split into lift that was worked and lift that was flown through, plus the share converted |
| Terrain | ground elevation under the whole track, height above it, the lowest point away from launch and landing, and the calibration's own closing error |

Plus a per-minute table bucketed by minutes since takeoff.

### Worked vs missed lift

The one derived figure worth explaining. A vario reads the wing's own sink
plus whatever the air is doing. Subtract the flight's measured neutral-glide
sink and what's left estimates the air:

```
air-relative lift ≈ vario − baseline sink
```

Where that is positive during straight flight, the lift was passed through.
Where it is positive while circling *and* height actually increased, it was
worked. The ratio is the conversion rate.

Two honest limits. It's an estimate of the air, not a measurement: a brief
brush may have been an unworkable bubble that no amount of turning would
have saved. And turning itself costs sink, so not every pass-through was a
mistake. What is worth acting on is repetition — encounters within 300 m of
each other are grouped, and the same patch hit three times is a real signal
rather than noise.

### The lift map

Every airborne second of every stored flight, pooled onto a grid over the
site. Each flight's vario is first measured against that flight's own
neutral-glide sink, which is what makes days comparable — the result
describes the air rather than the wing or the loading.

What decides whether a square means anything is **how many separate flights
visited it**, not how many samples landed in it. Three hundred samples from
one flight is one thermal on one day; thirty samples from ten flights is a
feature of the terrain. Squares below the threshold are hidden, and opacity
carries the count above it.

Colour is centred on the **site median**, not on zero. A pilot spends
disproportionate time circling in rising air, so the pooled median is
positive (+0.17 m/s on this logbook) and a zero midpoint would paint almost
the whole site as lift. Centred on the median, a square answers the useful
question: is this air better or worse than typical here?

A square is not one place. Height above the ground splits it into three
bands, because the air 60 m over a spur and the same coordinates 400 m up
give opposite advice and averaging them helps nobody:

| Band | What it is |
|---|---|
| under 100 m | on the terrain — ridge lift and triggers, nowhere to go but the slope. These squares really do point at the ground feature under them. |
| 100–200 m | clear of the slope but still over the spur that made the thermal. The normal working band. |
| over 200 m | free of the terrain. The thermal has drifted from its trigger, so the square says where you crossed it, not where it came from. |

That the bands differ is measured, not assumed. Across this logbook's
15.6 airborne hours the pooled median air-relative lift rises monotonically
with height above ground: **+0.06 m/s** under 100 m, **+0.23 m/s** from
100–200 m, **+0.31 m/s** above it. Of the 281 squares on the mixed map, 83
appear in more than one band, and the widest of them hides a 1.1 m/s spread
— +0.23 low, +0.74 mid, +1.31 high, all at one set of coordinates, where
the mixed square reads +0.74 and says nothing about either end.

The boundaries are where the time is, not round numbers. Time against
height here is strongly bottom-heavy (median 133 m, 95th percentile 359 m,
nothing above 549 m), so equal-width bands buy resolution where there is no
data: at a 150 m band width the 300–450 m band yields one square that
clears a three-flight bar, and the 450 m+ band yields none. Boundaries at
100 m and 200 m split airborne time 29/43/24% and leave 136 / 151 / 35
squares at the default resolution. Both are `Config` fields.

Every band is binned on the *same* lattice, anchored on the whole pooling
rather than on the samples being drawn. Anchoring it on the filtered subset
is the obvious shortcut and it slides the grid by a fraction of a square
whenever a band moves the south-westmost fix — which produced a map where
all 281 squares appeared in exactly one band. That looks like a perfectly
clean split and is two misaligned grids.

Anything within **30 m of the ground** is dropped from every band. That is
one SRTM post: below it the elevation model's own vertical error is the
size of the height being measured. It is also where the air stops being
air a pilot could use — the ground run, the flare, the rotor off the
takeoff lip. The square over the landing field used to read **+0.56 m/s**,
the best lift anywhere near it; that was the flare, and with the floor
applied the same square reads **−0.70 m/s**, which is what a pilot arriving
there actually finds. Takeoff moves the other way, from +0.49 to +0.62 m/s
once its ground run is out. On this logbook the floor removes 38.5 minutes
of 15.6 hours.

Flights with no elevation data degrade rather than disappear: they stay on
the mixed map, get their own "no terrain data" band, and are named in a
warning. They are in none of the three height bands, because a height
nobody knows cannot be sorted.

Pooling re-reads every IGC file and samples the elevation model under every
fix, which takes a few seconds for a season, while binning the result onto
a grid takes about ten milliseconds. The *pooled samples* are what gets
cached, so the first open of the Lift map waits once and every change of
square size, confidence bar or height band after that is instant. The model
is cache-only there — a page request never blocks on a tile download.

Two limits that shape how much to trust it:

- **It only knows where you flew.** A blank area is one never visited, not
  one without lift — and pilots fly where they already expect lift, so the
  map partly reflects belief rather than testing it.
- **It maps where thermals were contacted**, which is downwind of whatever
  triggered them. The height bands are the handle on that rather than a
  correction for it: the low band sits close to whatever set the thermal
  off, the high band an unknown distance downwind of it.

One honest cost of the clearance floor. Where the elevation model reads
high — a sharp ridge crest, which SRTM smooths — genuine low flight is
indistinguishable from standing on the ground. One square 1.7 km along the
ridge, visited on 13 flights with a median modelled height of 1 m, drops
out entirely. Either the pilot really was skimming it or the model is tens
of metres out there, and nothing in the data separates the two.

### The calm-air polar

Ozone publishes no polar for the Geo 6, and nothing else in this project can
stand in for one. `baseline_sink_ms` is the median vario over straight
flight, which is right for the questions it answers but is not a polar: a
vario reads the wing's sink *plus* whatever the air is doing, and a pilot
hunts rising air. The bias is visible directly — across these 28 flights
baseline sink runs from −0.29 m/s on the boomiest day to −1.31 m/s on the
calmest. That 1.0 m/s spread is weather, not wing.

So the polar needs a flight where the air was doing nothing, and that is
tested rather than assumed. `polar.py` keeps three questions apart, because
conflating any two is how a plausible wrong polar gets built.

**Was the air still?** Gates on the *spread* of the vario (convection is
lumpy whatever its mean), on the best sustained lift anywhere in the flight,
on height won back, and on the thermal detector finding nothing. On this
logbook 24 of 28 flights are rejected, including every flight with a
detected thermal.

The limit worth stating: this rules out convection, which shows up as
scatter. It cannot rule out an airmass rising or sinking *uniformly*, which
adds a constant to every sample and changes no spread statistic at all. That
residual is bounded empirically instead — see below.

**What was the airspeed?** A polar is sink against airspeed and the log
records ground speed; on one straight glide the two cannot be separated. The
way out is a complete turn. Over a full circle the ground-velocity vector
traces a circle of radius equal to the airspeed centred on the wind vector,
so fitting a circle to the per-fix velocities recovers both at once, with
good conditioning because a full turn samples every heading. Only whole
circles are used: a partial arc fits just as neatly while leaving the centre
free to slide along the arc — a confident-looking answer that is wrong in one
direction. The condition number is reported for exactly that reason.

This is deliberately not in `wind.py`, which measures drift of circle
*centres* in space, needs two full circles in one run, and threw away its
fitted-airspeed byproduct as uninformative. Here the airspeed is the point
and one circle is enough.

**Which seconds are on the polar?** Only straight, steady ones. A banked wing
carries a load factor of about 1/cos(bank) — it flies faster and sinks faster
and is not on the straight-flight polar at all. Turns are used for the wind
fit and for nothing else; straight segments for sink and for nothing else.

**One glide is one point.** A slope is offered only when the airspeed varied
by more than the wind could have invented: swinging the heading through 180°
in a wind of |w| moves the along-track component by 2|w|, manufacturing
exactly that much apparent speed range out of nothing. No flight in this
logbook is a speed run, so no slope is fitted on any of them.

**The error bar that matters is measured, not assumed.** The calm flights are
the same wing at the same weight, so in genuinely still air they would all
read the same sink. They do not. That disagreement is the vertical air motion
surviving the calm test, and it is several times the statistical error within
any one flight — so it is the dominant uncertainty, and it only exists
because more than one flight qualified.

**Weight is declared, never measured.** No IGC field carries all-up takeoff
weight, so `all_up_weight_kg` is a `Config` field the pilot supplies, and it
travels attached to every figure — a sink rate read at the wrong load is just
wrong. Sink scales as the square root of wing loading, and for one wing the
area cancels out of the ratio, so a point moves to another weight on
`sqrt(W_new / W_measured)` alone. That is why not knowing which size Geo 6
this is does not block re-weighting, and why `wing_area_m2` is left `None`
rather than guessed.

### Height above the ground

An IGC file records pressure altitude and GPS altitude. Neither knows what
is underneath the glider, and the format has no AGL field, so height above
ground has to be reconstructed from an elevation model. This uses SRTM at
1 arc-second, one degree square per tile, cached under
`~/.cache/flightdebrief/terrain` (override with `FLIGHTDEBRIEF_TERRAIN_CACHE`).
A season flown from one site is a single 19 MB download.

`import` is the only command that fetches anything. Analysis and the web app
read the cache and never touch the network, so a page request cannot block
on a download; a flight analysed with a cold cache reports its terrain
figures as unavailable rather than guessing.

**Nothing here trusts the absolute numbers.** Pressure altitude sits on the
1013.25 hPa datum rather than the day's QNH, GPS altitude sits on the WGS84
ellipsoid rather than the geoid the model uses, and the model itself reads
tens of metres out in steep ground. What *is* known is that the pilot was
standing on the ground before launch, so the recorded altitude is shifted by
one constant that puts the pre-launch fixes at the model's launch elevation.
That absorbs all four errors at once.

The landing is then left as a free check. With the offset fitted only at
launch, height above ground at touchdown should come out near zero, and
`closure_error_m` says how near — reported in the app rather than corrected.
Fitting both an offset and a scale to the two ends would drive the residual
to zero by construction, and a number that is zero by construction measures
nothing. Across the 28 flights here the residual has a median of −0.3 m and
an absolute median of 7.3 m.

That check also settled which altitude channel to use. Calibrated the same
way, the barometric channel closed 44 m out while the geometric channel
closed 7 m out, and solving the barometric residual back for temperature
gave a median 23.6 °C at the valley floor — a plausible Pokhara winter
afternoon, not a fitted fudge. So the discrepancy really is the
standard-atmosphere assumption: pressure altitude is kept for climb rates,
where its smoothness matters and a drifting datum cancels, and GPS altitude
supplies absolute height, where it does not.

## Design notes

**Altitude.** Pressure altitude drives everything vertical because it's
smoother; GPS altitude is carried alongside for cross-check and the two are
never mixed in one calculation. Pressure altitude here is ISA-referenced,
not QNH, so relative figures (gain, vario, glide ratio) are trustworthy
while absolute height above sea level is approximate.

Some logs have no usable pressure channel at all — a phone without a
barometer writes a constant zero while still claiming `HFPRSVARIO:Internal`
in the header. Those fall back to GPS altitude, which is noisier, and say
so in the report rather than showing a flight with no altitude.

**Wind comes from circle drift.** While circling, the pilot and the thermal
move downwind together, so the movement of the circle's centre is the wind.
Accuracy depends on measuring that over *whole* circles: comparing the two
halves of one circle measures the circle's own geometry instead, since two
opposing semicircle centroids sit about 1.27 radii apart whatever the wind
is doing — enough to invent 19 km/h out of still air.

Each circle is now fitted on its own. Over one circle the track is a circle
of unknown centre and radius translated at a constant drift velocity, and
holding the rotation rate fixed makes that model *linear* in centre, radius
and drift — so the rotation rate is the only thing searched over, and the
drift's covariance falls out of the normal equations. That gives a genuine
standard error on both speed and direction, and it needs only **one**
circle, where differencing successive centres needs two in the same turn
run. Coverage goes from 20 of 28 flights to 26; the two it cannot reach
never complete a single circle, and they say so rather than guessing.

Three things keep the fit honest, because a least-squares fit always
returns *something*:

- **A partial arc is rejected, not down-weighted.** Over a part circle the
  geometry aliases onto the drift term, so a radius that breathes ±20%
  through the turn — any pilot centring a thermal — reads a true 4.0 m/s
  wind as 2.4 m/s low over half a turn, against 0.08 low over a complete
  one. That is an error in the mean, which no error bar can absorb.
- **The formal covariance is inflated 4.5×.** It assumes independent
  position errors; real GPS error is autocorrelated and the radius wanders.
  Three measurements agree on the factor: synthetic AR(1) noise needs 2.8×,
  a breathing radius 2.5×, and on the real logs two circles inside one turn
  run — same wind, so their disagreement is error — differ by a median
  1.15 m/s where the raw covariance claims 0.21.
- **Circles are checked against each other.** Where they scatter more than
  their error bars allow, the quoted error is widened by the square root of
  the reduced chi-square instead of shrinking as 1/√n into false precision.

Both older methods are kept and reported, unchanged. Differencing circle
centres shares no algebra with the fit, so their agreement is the only
evidence on real data that either works: across the 20 flights where both
speak they agree to a median 1.4 km/h and 14°, correlating at 0.65, with no
detectable bias when restricted to the same circles (t = 1.2). The
whole-flight airspeed fit is the weakest of the three — its
constant-airspeed assumption makes it read about 2 km/h high — and is kept
because it uses the straight-flight parts of the track neither circle
method looks at.

The sharpest check costs nothing and runs over the real logs in the tests:
**wind does not care which way the pilot turns, and circle geometry does.**
Every artefact in this family reverses sign with the sense of rotation.
Across 160 right-hand and 124 left-hand fitted circles the mean
right-minus-left drift is +0.26 m/s east (t = 0.85) and +0.11 m/s north
(t = 0.94) — no handedness, where the semicircle bug would have shown
5.3 m/s.

**Extensions are read from the file.** The I record declares which columns
hold fix accuracy, ground speed and heading. Those columns are parsed from
the declaration, not hardcoded — so a log from a different recorder won't be
silently misread.

**GPS over the logger's own fields.** Ground speed comes from positions
rather than the `GSP` field, whose unit was never confirmed; heading comes
from the bearing between fixes rather than `HDT`, whose meaning (compass vs
course) was never confirmed. Both raw fields are still parsed and kept.

**Timestamps, always.** The fix interval isn't reliably 1 Hz — 2-3 second
gaps appear — so every rate divides by actual elapsed time, and time-in-band
shares are weighted by duration rather than counting fixes.

**A trend has to beat its own uncertainty.** The direction label on each
trend chart comes from a t-test: the least-squares slope against its own
standard error, at 95%. Comparing the slope against the spread of the
values — the obvious first approach — is far too easy to clear when there
are few points, and happily called three monthly averages "improving". With
one degree of freedom the bar is t = 12.7, so three points establish
nothing, which is the honest answer.

**Measured, not assumed.** The neutral-glide sink rate is the median vario
over straight-flight samples in that flight, replacing an assumed 1.1 m/s
still-air sink. It reflects this wing, this loading and this pilot — but
it's an empirical number for one flight, not a polar.

**Honest about the weak numbers.** Short flights, logs without a real
barometer, and poorly-constrained wind fits all produce warnings rather than
precise-looking figures. The wind estimate in particular is reported with
its confidence and, when circles are available, the spread between
per-circle drift estimates.

## Layout

```
src/flightdebrief/
  config.py        Config dataclass — every tunable threshold
  parser.py        H/I/B records -> Fix / FixSeries; dynamic I-record offsets
  geo.py           haversine, bearing, local projection
  series.py        speed, vario, heading, turn rate
  trim.py          launch/landing detection
  metrics.py       whole-flight summary, baseline sink, per-minute table
  segments.py      lift segments, turns, thermals, glide ratio
  opportunities.py lift worked vs lift flown through
  heatmap.py       lift pooled across flights onto a grid
  wind.py          grid-search fit + circle-drift cross-check
  polar.py         calm-air detection, sink vs airspeed, wing-loading scaling
  analysis.py      the pipeline: file in, one Analysis out
  report.py        JSON serialisation
  store.py         SQLite persistence and trend queries
  web/api.py       JSON API; serves the built frontend
  cli.py           serve and import

frontend/src/
  api.ts                     typed client
  components/Barograph.tsx   height vs time, turns and lift marked
  components/TrackMap.tsx    track coloured by vario (Leaflet)
  components/LiftOpportunities.tsx
  components/mapkit.ts       base layers and fullscreen, shared by both maps
  pages/                     FlightList, FlightDetail, Trends, LiftMap, Polar
```

The layering is deliberate: nothing that computes a number lives above
`analysis.py`. The CLI, the API and the web app are all renderers over the
same `Analysis` object, so they cannot disagree.

## Tests

```bash
uv run pytest                      # Python: 642 tests
cd frontend && npm test            # frontend: 117 tests
```

### Regenerating captured data

Two sets of committed files are captured rather than written by hand, and
both have a deliberate regeneration step:

```bash
uv run python scripts/freeze_golden.py           # review what moved
uv run python scripts/freeze_golden.py --write   # accept the new numbers
uv run python scripts/capture_fixtures.py        # frontend test fixtures
```

The frontend fixtures are verbatim API responses, which is what lets the
component tests catch what a type declaration cannot — a field that really
comes back null, an empty array where the UI assumed a row. Recapture them
after any change to a response shape rather than editing the JSON.

### Looking at the frontend

Tests can tell you a component renders; they cannot tell you it looks right.
The track map passed its tests for a whole release while being completely
broken on screen, because the component caught the exception and showed a
placeholder. Drive a real browser instead:

```bash
./scripts/shoot.sh                 # all views, light and dark -> .screenshots/
./scripts/shoot.sh '#/flights/12'  # one route
```

It starts the server if one isn't running and shoots with headless Chrome.

Three layers. Unit tests check each stage against synthetic data with known
answers — a known climb rate, a known number of circles, an injected wind
the fit has to recover. Golden tests freeze the full output for a fixed
reference set of real flights, so a change to any metric definition shows up
as a diff; every other real flight still runs through the property and
consistency tests. Frontend
tests render each view against captured real API responses, which catches
the mismatches a type declaration cannot: a field that is actually null, an
empty list where the UI assumed a row.

`raw-igc/` (flight logs) and `docs/` are gitignored, so the golden suite
skips on a fresh clone; the unit tests run off committed synthetic fixtures
and still cover the logic. Drop your own `.igc` files into `raw-igc/` and the
suite covers them without a snapshot; promote one into the reference set only
when it exercises something the set does not.

Re-freezing goldens is deliberate — there's no silent snapshot update:

```bash
uv run python scripts/freeze_golden.py          # show what would change
uv run python scripts/freeze_golden.py --write  # commit the new values
uv run python scripts/freeze_golden.py --add 20261211-124959  # preview promoting a flight (add --write)
```

Synthetic fixtures (malformed records, midnight rollover, missing I record,
no barometer) are regenerated with `uv run python scripts/make_fixtures.py`.

### Validation

The rewrite reproduces the original prototype scripts exactly on every
shared metric across all five real flights — airtime, track length,
launch/landing altitude, total climb, thermal count and glide ratio. Launch
and landing detection also reproduces the one case the original spec had
verified by hand against the raw records (the 11 Nov sledder: 12:12→12:24
local, 1564 m → 750 m).

## Roadmap

Done: parsing and detection, single-flight metrics, worked/missed lift,
per-circle wind by least squares, evidence-linked flags, SQLite
persistence, the JSON API, and the web app with barograph, track map,
trends, the personal lift map and the calm-air polar. The base map carries
contour lines (with street and satellite as alternates) and a fullscreen
control. The lift map is terrain-aware: squares are split by height above
the ground and the ground run at each end is kept out of them (see *The
lift map*).

Still to come:

- **Evidence-linked flags** — rule-based observations that point at the
  seconds that triggered them (left the launch area within three minutes,
  started a turn in sink, flew through strong lift without turning).
- **Reconcile the two single-circle wind fits** — merging two parallel
  branches left the project with two of them. `wind.py` fits a circle to the
  *positions* over one turn and is now the headline estimate; `polar.py`
  fits a circle to the *ground-velocity vectors* over one turn, which yields
  wind and airspeed together, and is used only to make the polar's airspeed
  honest. They agree on 9 November to within about 1 km/h but disagree by
  40 degrees in direction, and neither has been checked against the other
  across the logbook. One of them should win.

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

Four views: a sortable logbook, a per-flight page with a barograph and a
vario-coloured track map, trends across flights, and a lift map pooling
every flight. Hovering the barograph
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
| Wind | measured from the drift of successive circles, with a whole-flight fit as an independent cross-check and a confidence level |
| Lift opportunities | every encounter with rising air, split into lift that was worked and lift that was flown through, plus the share converted |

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

Pooling re-reads every IGC file, which takes a few seconds for a season,
while binning the result onto a grid takes about ten milliseconds. The
*pooled samples* are what gets cached, so the first open of the Lift map
waits once and every change of square size or confidence bar after that is
instant.

Two limits that shape how much to trust it:

- **It only knows where you flew.** A blank area is one never visited, not
  one without lift — and pilots fly where they already expect lift, so the
  map partly reflects belief rather than testing it.
- **It maps where thermals were contacted**, which is downwind of whatever
  triggered them. Correcting for that needs height above terrain, which
  this project does not have yet.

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
is doing — enough to invent 19 km/h out of still air. Successive full-circle
centres are differenced instead, which recovers an injected wind to within
0.1 km/h in tests and reads zero in calm. The whole-flight airspeed fit is
kept only as a cross-check; its constant-airspeed assumption makes it read
about 2 km/h high.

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
  pages/                     FlightList, FlightDetail, Trends, LiftMap
```

The layering is deliberate: nothing that computes a number lives above
`analysis.py`. The CLI, the API and the web app are all renderers over the
same `Analysis` object, so they cannot disagree.

## Tests

```bash
uv run pytest                      # Python: 343 tests
cd frontend && npm test            # frontend: 78 tests
```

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
the fit has to recover. Golden tests freeze the full output for every real
flight, so a change to any metric definition shows up as a diff. Frontend
tests render each view against captured real API responses, which catches
the mismatches a type declaration cannot: a field that is actually null, an
empty list where the UI assumed a row.

`raw-igc/` (flight logs) and `docs/` are gitignored, so the golden suite
skips on a fresh clone; the unit tests run off committed synthetic fixtures
and still cover the logic. Drop your own `.igc` files into `raw-igc/` and
freeze snapshots for them.

Re-freezing goldens is deliberate — there's no silent snapshot update:

```bash
uv run python scripts/freeze_golden.py          # show what would change
uv run python scripts/freeze_golden.py --write  # commit the new values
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
SQLite persistence, the JSON API, and the web app with barograph, track map,
trends and the personal lift map. The base map carries contour lines (with
street and satellite as alternates) and a fullscreen control.

Still to come:

- **Terrain elevation model** — every height in the app is currently height
  above launch. A real elevation model would give height above ground, which
  is the number that actually matters when deciding whether to commit to a
  glide, and it would let the lift map correct each sample for the terrain
  underneath it instead of pooling raw positions.
- **Evidence-linked flags** — rule-based observations that point at the
  seconds that triggered them (left the launch area within three minutes,
  started a turn in sink, flew through strong lift without turning).
- **Per-circle wind fit by least squares** — the current method differences
  successive circle centres, which is unbiased but needs two full circles in
  one turn run, so 8 of 28 flights yield nothing. Fitting centre + drift +
  rotation to a single circle would recover wind from one turn, with a real
  uncertainty.
- **Calm-air polar** — extract real sink-vs-speed points from a dedicated
  smooth-air glide test, surfaced as a view in the web app. Ozone publishes
  no polar for the Geo 6, and thermic flight data can't supply one: a vario
  cannot separate the wing's sink from the air's motion, and a pilot spends
  their time in rising air, so the measured average is biased optimistic.
  Once there are real points, sink scales as the square root of wing loading
  to any takeoff weight.

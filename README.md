# flight-debrief

Paragliding flight-log analysis for IGC files from the Gaggle app. Answers
four questions about a flight: how long and how high, where the height went,
how much lift was found, and how much of that lift became climb.

Built for a low-B wing (Ozone Geo 6) in Nepal, where the pilot can thermal
but tends to run out of height within a few minutes of launch. The analysis
is for self-coaching, not competition scoring — nothing here is
IGC-validated or signed.

## Usage

```bash
uv sync                                                  # install
uv run flightdebrief analyze raw-igc/<flight>.igc        # text report
uv run flightdebrief analyze raw-igc/<flight>.igc --json  # machine-readable
uv run flightdebrief analyze <flight>.igc --config my.toml  # override thresholds
```

Inside Claude Code, `/flight-debrief <path.igc>` runs the analysis and
narrates it against the three coaching questions. The skill only reads the
CLI's JSON — it never computes a number itself.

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
| Wind | whole-flight grid-search fit plus a per-circle drift cross-check, reported with a confidence level |

Plus a per-minute table bucketed by minutes since takeoff.

## Design notes

**Altitude.** Pressure altitude drives everything vertical because it's
smoother; GPS altitude is carried alongside for cross-check and the two are
never mixed in one calculation. Pressure altitude here is ISA-referenced,
not QNH, so relative figures (gain, vario, glide ratio) are trustworthy
while absolute height above sea level is approximate.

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
  config.py     Config dataclass — every tunable threshold
  parser.py     H/I/B records -> Fix / FixSeries; dynamic I-record offsets
  geo.py        haversine, bearing, local projection
  series.py     speed, vario, heading, turn rate
  trim.py       launch/landing detection
  metrics.py    whole-flight summary, baseline sink, per-minute table
  segments.py   lift segments, turns, thermals, glide ratio
  wind.py       grid-search fit + circle-drift cross-check
  analysis.py   the pipeline: file in, one Analysis out
  report.py     text and JSON rendering
  cli.py        argparse entry point
```

## Tests

```bash
uv run pytest
```

Two layers. Unit tests check each stage against synthetic data with known
answers — a known climb rate, a known number of circles, an injected wind
the fit has to recover. Golden tests freeze the full output for every real
flight, so a change to any metric definition shows up as a diff.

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

Phase 1 (parsing, detection, single-flight metrics) is done. Still to come:

- **Missed-lift detection** — find where straight flight passed through
  rising air relative to the measured baseline, ranked by lift × duration.
- **Report with charts** — height against time with turns and lift marked, a
  track map coloured by vario, a vario histogram.
- **Multi-flight trends** — persist per-flight metrics and chart airtime,
  height gained, share of turns that gained height, and early height loss
  across a season. The `--json` output is the ingestion format.
- **Evidence-linked flags** — rule-based observations that point at the
  seconds that triggered them (left the launch area within three minutes,
  started a turn in sink, flew through strong lift without turning).
- **Per-circle wind fit** with a real uncertainty, replacing the
  whole-flight grid search.

Open questions: whether to use a published Geo 6 polar instead of the
empirical baseline sink, and whether to fetch a terrain elevation model for
height above ground rather than height above launch.

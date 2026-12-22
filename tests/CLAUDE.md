# Testing reference (`tests/`)

Loaded when you work in this directory. Run everything with `scripts/t` (see `scripts/CLAUDE.md`). Root
`CLAUDE.md` has the conventions and working agreements.

## Tests

Layout: `tests/unit/` (synthetic flights with **known answers**), `tests/golden/` (every real log),
`tests/conftest.py` (`REAL_FLIGHTS` = every log, `REFERENCE_FLIGHTS` = the ones with a snapshot, `requires_real_flights` skip marker, `sample_flight` = the short
2026-11-11 sledder), `tests/fixtures/synthetic/*.igc` (made by `scripts/make_fixtures.py`, each a real
log deliberately broken one way: short file, no I record, midnight rollover, malformed lines, blank
extensions, no barometer). Frontend: `frontend/src/__tests__/app.test.tsx` and `trends.test.ts`
(vitest + testing-library; `setup.ts` stubs `ResizeObserver` and `matchMedia`, which jsdom lacks).
Counts change; the README carries the current ones.

**Run tests with `scripts/t`.** It sets `NO_COLOR=1` and `FLIGHTDEBRIEF_TERRAIN_OFFLINE=1` (no tile
download mid-run), prints one line per passing suite, and on failure prints the failing ids, then the
`E` assertion lines capped at 200 chars each (a failing assertion on a dataclass prints its whole repr on
one line), and the path of the full log. It exits non-zero on failure. Use raw `pytest` when you need the
full trace.

**The lesson behind the suite: tests here have repeatedly confirmed what the author believed instead
of checking what was true.** The track map shipped completely broken because a test accepted "either
the map or its error placeholder" and a comment blamed jsdom. Rules that follow:
- Assert that a thing **succeeds**, not that it renders something. Never write a test that passes in
  both the working and the broken state.
- Validate against the real logs and include **a check whose outcome you cannot predict**. A too-tidy
  result (every square in exactly one band; every flight "improving"; every confidence level moving up)
  is a reason to look harder.
- Prefer **bounds with the measured value in the message** over a frozen value with a tolerance (a
  snapshot of what the code does is the documented failure mode). The wind and polar golden tests
  follow this.
- Prefer **negative** tests: each gate whose job is to not fire needs a case that exercises it (the
  flag gain gate is redundant on the real logs, so only a synthetic test covers it). Tests that pass
  *by rejecting* matter as much as those that recover a number.
- Check **evidence indices against the track**, not just existence (mutating cited indices by 5 fails
  20 of 28 flights; citing `end_idx` instead of `start_idx` fails the browser test by 90 s).
- For UI work, **run `shoot.sh` and open the PNG**. A component can pass every assertion and be wrong
  on screen; that is how the map was broken and how two more bugs were then found immediately.

Unit-test construction pitfalls (all hit before):
- Synthetic circles must join smoothly: a lead-in that teleports (67 m) or arrives at the wrong
  tangent creates a fake turn. Approach along the tangent.
- Synthetic circles show +-1.2 deg/s turn-rate oscillation from discretisation: assert the mean plus a
  bound, not equality.
- A synthetic flight must have **ground time** if the test needs a terrain calibration (the offset
  absorbs a descent that starts immediately).
- A synthetic elevation tile must be fine enough that a single cell is crossed in a few seconds, or a
  "one bad cell" test is not a spike at all.
- Selector ambiguity: `getByText('Flights')`, `'Wind'`, `'Above ground'` each matched a card title, a
  stat label or a tooltip row. Use `getByRole`, scope with `within(...)`, and read a value from beside
  its own label.

**Golden suite** (`tests/golden/`; needs `raw-igc/`). It has two kinds of test, and only one needs snapshots.
- **Snapshot comparison, over a fixed REFERENCE SET.** `test_matches_frozen_snapshot` compares
  `to_dict(analyze(...))` to `tests/golden/data/<stem>.json` (tolerance 1e-6) for the flights that **have a
  snapshot** (`REFERENCE_FLIGHTS`, defined by which snapshots exist). Adding a log to `raw-igc/` does **not**
  create a snapshot and does not fail anything. `test_every_snapshot_has_its_log` guards the other
  direction: a snapshot whose log has gone fails, so the set cannot shrink silently.
- **Property and consistency tests, over EVERY log** (`REAL_FLIGHTS`; no snapshot needed): physical
  plausibility, finite JSON, turn accounting, flag evidence checked against the track, plus
  `test_wind_methods.py` (cross-method consistency incl. the handedness test) and `test_polar_detector.py`
  (rejects every thermic flight; checks the 9 Nov glide against the pilot's own account, including finding
  the brief near-neutral patch the pilot recalled and not being disqualified by it).

**Re-freezing is deliberate and the reference set grows only on purpose.** `uv run python
scripts/freeze_golden.py` prints what moved (no flag overwrites silently); `--write` commits it. To promote a
flight: `--add <date-time>` previews, `--add <date-time> --write` adds it. Promote a flight only when it
exercises something the set does not (another recorder, no barometer, a new site, a failure mode): each
snapshot commits that flight's lift-encounter coordinates to the public repo. Run `import` first for a flight
from a new region (analysis is cache-only, so a missing tile would freeze terrain as unavailable). When
goldens drift on an existing flight, read the diff and explain every moved number.

**Skips.** Golden tests skip when `raw-igc/` is absent (a fresh clone has snapshots but not the logs)
and skip the terrain comparison when the elevation cache is cold (`_skip_if_terrain_is_cold`: a
missing input, not a regression). Check with `FLIGHTDEBRIEF_TERRAIN_CACHE=<empty> FLIGHTDEBRIEF_TERRAIN_OFFLINE=1
uv run pytest` (expect only skips).

**Network caveat.** Unit tests never fetch by design (`ElevationModel.from_grids`, cache-only
`analyze`), **but anything that goes through `store.import_*` / `flightdebrief import` defaults to a
fetching model**, so a cold cache plus network could download a tile mid-suite. Set
`FLIGHTDEBRIEF_TERRAIN_OFFLINE=1` to guarantee no network. (An autouse fixture enforcing this would be
a worthwhile hardening; it is not in place.)

**Frontend fixtures** are verbatim API responses captured by `scripts/capture_fixtures.py`; never hand
edit. Two flights anchor them: a long thermic flight (2026-11-13) and a "sledder" (2026-11-09) that
exercises the no-data paths (no worked lift, no thermals). Wind is now measured on the sledder, so two
frontend tests construct the weak-wind state in-test with a comment saying why.

## The logbook (measured Dec 2026; treat numbers as dated)

28 flights (May and Nov-Dec 2026), ~15.6 airborne hours, 54,928 lift samples; launch ~1640-1750 m
modelled (Sarangkot ~1590 m), landing near Phewa lake ~797 m. **The logbook is now 33 flights.** The
five logs from 11-17 Dec are deliberately **outside the reference set** (28 snapshots): they run through every
property and consistency test, including the wind-method and polar-detector tests, but have no snapshot. Keep
the golden set fixed unless a flight adds coverage the set lacks. A real-data test that derives a place or a
count from the logbook's composition will break as flights are added (`test_the_floor_removes_the_ground_run_and_the_flare`
did: it took "the landing field" as the median of every flight's last fix, which is not a real place; now the
fields are pinned by coordinates, `LAKESIDE_LANDING`/`WEST_LANDING` in `tests/unit/test_heatmap.py`, and a second
test records that the west field does not invert).
- 7 logs (all May) have a dead pressure channel (GNSS substituted). 19 flights contain detected
  thermals; 4 pass the calm test; 24 rejected for the polar. 21 flights carry at least one flag.
- Vario IQR: calm 0.43-0.74 m/s, thermic 0.91-1.57. Baseline sink ranges -0.29 to -1.31 m/s.
- Terrain closure: median -0.3 m, abs median 7.3 m, worst +59.7 m (the log that ends airborne).
- Lift map: AGL median 133 m, p95 359 m, max 549 m; site median air-relative lift +0.171 m/s.
- Wind: 26 of 28 with a fit; confidence 22 good / 4 moderate / 2 low.

## Failure catalogue (what went wrong, so it does not again)

1. **Map completely broken** (fitBounds after adding 2,852 polylines); a broad try/catch + a test
   accepting the fallback hid it. Now `buildMap` must succeed and the fallback prints the error.
2. **Empty error message is falsy** -> perpetual spinner. `errorMessage()` is never empty.
3. **Semicircle wind bug** inflated wind ~19 km/h; it also reversed an earlier claim about which method
   read high.
4. **Dead barometer** (constant 0 pressure altitude, header still claims a vario): every height zero.
   GNSS substitution in `analyze()` and, later, in `/series` (the chart had not applied it).
5. **Trend significance** called 3 monthly points "improving" (spread-based test). Replaced by a df-aware
   t-test on the slope.
6. **Glide ratio rendered "9"**: precision inferred from the unit. Backend declares `digits`.
7. **`n_missed` as a trend** confounded by airtime. Dropped.
8. **Stale `index.html`** looked like an unfixed bug. Served `no-cache`; hard refresh (Cmd+Shift+R) first.
9. **Stray servers** left running from my own debugging, and a `shoot.sh` that killed the wrapper but not
   uvicorn.
10. **Pressure altitude closes ~44 m out** over an 800 m descent (standard-atmosphere assumption) ->
    GNSS for absolute height.
11. **`min_agl` ~0 for every flight** (launch is zero by construction, landing by physics) and a single
    bad DEM cell reading as a low pass -> exclude both ends + 9 s rolling median.
12. **Misaligned lift-map grids** per band (frame derived from the subset) looked like a perfect split.
13. **Lift map rewarded the landing field and takeoff lip** (flare and rotor) -> 30 m clearance floor.
14. **Weak confirming tests** in several places (a "success or fallback" test; selectors matching
    two elements; a threshold test whose instance was not a spike). Each was found only by looking at
    output rather than at a green suite.
15. **`git add -A` swept agent worktrees into a commit** as embedded repositories. Now gitignored.

# flight-debrief: agent guide

Paragliding IGC log analysis for one pilot (Ozone Geo 6, flying Sarangkot over Pokhara, Nepal; local time
UTC+5:45). numpy core -> SQLite -> FastAPI JSON API -> React/Vite web app. The question it exists to
answer: **of the rising air a flight touched, how much did the pilot turn into height?**

**This file is short on purpose: it loads every session.** The detail lives in nested files that load when
you work in that directory. If one has not loaded, read it before changing that area.

| File | Holds |
|---|---|
| `src/flightdebrief/CLAUDE.md` | every backend module (decisions, numbers, gotchas), config thresholds, API, known issues |
| `frontend/CLAUDE.md` | pages, components, charts, theming, UI-specific traps |
| `tests/CLAUDE.md` | test philosophy and pitfalls, the golden reference set, the logbook's measured facts, failure catalogue |
| `scripts/CLAUDE.md` | freeze_golden, capture_fixtures, shoot.sh, scripts/t |

Code comments carry per-function reasoning (why, the rejected alternative, the measured number). Read a
file's comments before changing it, and write new ones in that style.

## Stance
- A tool for self-analysis and improvement. Never frame the pilot as having a weakness to diagnose;
  observations are neutral and cite their evidence.
- Honest about uncertainty: weak numbers produce warnings; an uncomputable value is `null`, never `0`; a
  detector that cannot establish something says so (the polar refuses to draw a curve through one point).
- One renderer per number: everything is computed upstream of `analysis.py` and rendered only by the web
  app. The CLI is just `serve` and `import`; do not add report commands back.
- Estimates are labelled estimates. "Missed" lift is rising air flown through, not a mistake; the signal
  worth acting on is repetition.
- Provenance: the code replaced prototype scripts in the gitignored `docs/`; comments cite their line
  numbers. You never need them, and their known weaknesses were fixed on purpose.

## Commands
```bash
uv sync --extra web                              # Python deps (uv, Python 3.11, src layout, numpy-only core)
(cd frontend && npm install)
scripts/t                                        # BOTH suites, terse. Use this, not raw pytest/vitest.
scripts/t py tests/unit/test_wind.py -k circle   # Python only, any pytest args
scripts/t js                                     # frontend only
(cd frontend && npx tsc --noEmit)                # typecheck
(cd frontend && npm run build)                   # the server serves frontend/dist: rebuild to see changes
uv run flightdebrief import raw-igc/             # analyse + store; the only step that may use the network
uv run flightdebrief serve                       # http://127.0.0.1:8000 (Ctrl+C); Vite dev :5173 proxies /api
./scripts/shoot.sh '#/flights/12'                # headless-Chrome screenshot to .screenshots/
```
Env: `FLIGHTDEBRIEF_DB` (default `./flights.db`), `_IGC_DIR` (`./raw-igc`), `_CONFIG` (TOML overriding
`Config`; unknown fields raise), `_FRONTEND`, `_CORS`, `_TERRAIN_CACHE` (`~/.cache/flightdebrief/terrain`),
`_TERRAIN_OFFLINE` (any value: never fetch elevation tiles).

Data: `raw-igc/<name>.<YYYYMMDD>-<HHMMSS>.igc` are the pilot's real logs (gitignored, personal, never
modified). `flights.db` is their real logbook; use a throwaway DB for experiments.

## Architecture
`parser -> series -> trim -> [metrics | segments | opportunities | wind | terrain | flags | polar] ->
analysis.analyze() -> Analysis`. `store` (SQLite) persists it; `heatmap` and `polar.pool_polar` pool across
flights; `web/api.py` serves; the frontend renders. **Nothing that computes a number lives above
`analysis.py`.**

`analyze()`: parse; `choose_altitude_source` (pressure unless dead, else GNSS); series on the whole file,
`detect_trim`, slice to the airborne window and **recompute the series on the slice** (smoothing must not
reach into ground time); metrics, segments, opportunities, wind, flags, polar; terrain calibrated on the
**whole file** (it needs the ground time at each end) then sliced; warnings assembled.

- **Index spaces.** Every `start_idx`/`end_idx` (lift segments, turns, opportunities, flag evidence) is an
  inclusive index into the **airborne** series. `/series` decimates and returns `source_index`; the UI maps
  through it. Never invent a second mapping.
- **Stored vs re-derived.** SQLite holds computed results (headline columns + `analysis_json`), never raw
  fixes. `/series`, heatmap and polar pooling **re-parse and re-analyse** the IGC files on demand, so
  anything an endpoint re-derives must apply the same transforms as `analyze()` (the series endpoint once
  skipped the GNSS substitution and drew seven flights flat at zero).
- **Network boundary.** `analyze()` is cache-only. `store.import_*` defaults to a fetching model, so `import`
  is the only step that downloads (one ~19 MB SRTM tile). The web app reads the cache, never blocks on it.
- **Caches** in `web/api.py` (pooled heatmap samples, polar) are keyed on flight count: an import that
  changes the count invalidates them; re-importing the same flights or changing a threshold does not, so
  restart.

## Conventions (the nested files refer to these by number)
1. Every rate divides by the actual dt between fixes, never an assumed 1 Hz; time shares are dt-weighted.
2. GPS-derived speed and heading, not the logger's `GSP`/`HDT` (units/meaning unconfirmed; still parsed).
3. Extensions come from the I record, never hardcoded columns.
4. NaN never leaves the backend: `report._clean` -> `None`; SQLite NULL. The UI shows null as an em dash.
5. A missing elevation is NaN, never 0 (zero reads as sea level and becomes a 1600 m error).
6. All thresholds live in `config.py` (frozen dataclass) with a comment giving provenance or the
   measurement that fixed them. No magic numbers in modules.
7. One threshold per question: "is it turning?" is `turn_rate_threshold_deg_s` (4) everywhere; the one
   exception is the looser 8 deg/s `baseline_straight_turn_rate_deg_s`.
8. Altitude: two channels, two jobs. Pressure for rates (smooth; a drifting datum cancels); GNSS for absolute
   height and terrain clearance (pressure assumes a standard atmosphere, ~40 m drift over an 800 m descent).
   Never mix them inside one calculation.
9. A least-squares fit always returns something: gate the cases where it is not the quantity (partial arcs,
   ill-conditioning, zero residual). Reject rather than down-weight when the error is a bias, not noise.
10. Report, do not correct, the honest check: a calibration's free residual (terrain closure at landing) is
    an error bar. Fitting a second parameter to zero it would make the check measure nothing.
11. Comments explain why, including the rejected alternative and the number that settled it; one that
    restates the code is noise.
12. Choose on the evidence, not the answer (the polar's headline flight is the one with the least lift in
    the air that also measured airspeed, never "the one that read the most sink").

## Working agreements
- **Servers:** do not start or leave any running. The pilot runs `serve` and stops it with Ctrl+C; **port
  8000 is theirs**. If you must start one, use another port and kill the children as well as the `uv run`
  wrapper (`shoot.sh` does this).
- **Data:** never touch `flights.db` or `raw-igc/`.
- **Privacy:** goldens, fixtures and filenames already hold the pilot's name and real coordinates in a public
  repo. Add no personal detail (no email); anonymise before any new exposure (removing already-pushed
  content needs a history rewrite).
- **Verify, do not assume:** run the WHOLE suite with `scripts/t` before claiming green (a data-dependent test
  went red when the logbook grew and was missed by running one directory); for UI changes run `shoot.sh` and
  look at the PNG; report failures and skips faithfully.
- **Token hygiene:** do not read whole data files (goldens and fixtures are 13-35k tokens each; use grep/jq);
  read large files with offset/limit and do not re-read one already in context; pipe noisy shell output through
  `head`, `tail` or `grep` (e.g. `| tail -n 50`); crop screenshots; name the file or function instead of
  exploring; send broad searches to an Explore subagent so file contents stay out of this context; use
  `scripts/t`, not raw test output.
- **Shell:** `ls` is aliased to `eza` and rejects some arguments (use `find`/`command ls`); `cd` persists, so
  use absolute paths; macOS TCC can block reading `~/Desktop`.
- **Worktrees:** each needs `ln -s <main>/raw-igc raw-igc`, `uv sync --extra web`, `npm install`, and a
  distinct `PORT=` for shoot.sh. `.claude/worktrees/` is gitignored; never `git add -A` blindly. Merging
  parallel branches: keep both sides of append-conflicts, regenerate goldens/fixtures instead of hand-merging
  JSON, reconcile `SCHEMA_VERSION`.
- **Git:** commit messages explain the reasoning; do not push unless asked; end commits with the attribution
  line the harness specifies.
- **README drift:** its "Altitude" note says GPS altitude is never mixed with pressure (terrain now uses GNSS
  for absolute height) and its Layout block omits `terrain.py`/`flags.py`. The CLAUDE.md files win.

# Scripts reference (`scripts/`)

Loaded when you work in this directory.

## Scripts

- `t [py [pytest args]|js]`: **run the test suites tersely; use this instead of raw pytest/vitest.** A pass is
  one line per suite; a failure lists the failing ids first, then the `E` assertion lines capped at 200 chars
  (a failing assertion on a dataclass prints its whole repr on one line), then the path of the full log. Sets
  `NO_COLOR=1` and `FLIGHTDEBRIEF_TERRAIN_OFFLINE=1` (no tile download mid-run). Exits non-zero on failure.
  Run raw `pytest` only when you need the full trace.
- `freeze_golden.py`: works from the **existing snapshots** (the reference set), flattens them to dotted
  paths, summarises long lists by length (`_LIST_KEYS`, includes `circle_fits`), prints a diff; `--write`
  freezes; `--add <date-time>` promotes a flight into the set; lists logs outside the set (informational,
  exit 0); exits 1 on a pending change or a snapshot with no log.
- `capture_fixtures.py`: imports every log in `raw-igc/` into a **throwaway DB**, hits the API through
  `TestClient`, writes 8 fixtures **compact** (not pretty-printed: one number per line turns a
  decimated series into a 400 kB file), decimates series to 300 points, forces
  `source_available: true`. Run after **any** response-shape change. May reach the network once for a
  cold tile. On a merge, regenerate instead of resolving JSON conflict markers.
- `make_fixtures.py`: regenerates the synthetic broken IGC fixtures from a real log; only when a
  fixture must change.
- `shoot.sh [route]`: headless Chrome to `.screenshots/` (gitignored). `PORT` (default **8145**,
  collides when several worktrees are live), `OUT`, `HEIGHT` (default 2400), `CHROME`. Starts its own
  server only if none answers, and **kills children as well as the `uv run` wrapper** on exit (the
  wrapper alone leaves uvicorn holding the port). Light/dark via `--blink-settings=preferredColorScheme`.
  Point it at a database with `FLIGHTDEBRIEF_DB`. The default run only sees a full logbook; to see a
  "no data" state pass a route against an empty DB.

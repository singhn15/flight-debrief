"""JSON API over the analysis core.

A second renderer alongside the CLI's text and JSON output, reading the same
stored results. No analysis logic lives here: endpoints query the store, or
re-run the same `analyze()` the CLI calls.

Everything configurable comes from the environment so the same code runs
locally and deployed:

    FLIGHTDEBRIEF_DB         SQLite path (default ./flights.db)
    FLIGHTDEBRIEF_IGC_DIR    where to find IGC files (default ./raw-igc)
    FLIGHTDEBRIEF_CONFIG     optional TOML overriding analysis thresholds
    FLIGHTDEBRIEF_FRONTEND   built frontend directory to serve
    FLIGHTDEBRIEF_CORS       comma-separated extra allowed origins
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .. import heatmap as heatmap_mod
from .. import polar as polar_mod
from .. import store
from .. import terrain as terrain_mod
from ..analysis import analyze, choose_altitude_source
from ..config import Config
from ..parser import parse_igc
from ..report import clean_json, to_dict
from ..series import compute_series
from ..trim import detect_trim

API_PREFIX = "/api"

# Vite's dev server, so the frontend can run hot-reloading against this API.
DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


def load_config() -> Config:
    path = os.environ.get("FLIGHTDEBRIEF_CONFIG")
    return Config.from_toml(path) if path else Config()


def frontend_dir() -> Path | None:
    """The built frontend, if there is one.

    Defaults to the sibling `frontend/dist` of the repo root so
    `flightdebrief serve` works straight after a frontend build, without
    configuration.
    """
    configured = os.environ.get("FLIGHTDEBRIEF_FRONTEND")
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_dir() else None
    default = Path(__file__).resolve().parents[3] / "frontend" / "dist"
    return default if default.is_dir() else None


@contextmanager
def db():
    conn = store.connect()
    try:
        yield conn
    finally:
        conn.close()


app = FastAPI(
    title="flight-debrief",
    description="Paragliding IGC flight analysis",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=DEV_ORIGINS
    + [o for o in os.environ.get("FLIGHTDEBRIEF_CORS", "").split(",") if o],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get(f"{API_PREFIX}/health")
def health() -> dict:
    with db() as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM flights").fetchone()["n"]
    return {
        "status": "ok",
        "flights": count,
        "db": str(store.db_path()),
        "igc_dir": str(store.igc_dir()),
        "frontend": str(frontend_dir()) if frontend_dir() else None,
    }


@app.get(f"{API_PREFIX}/config")
def get_config() -> dict:
    """The thresholds the analysis is running with, so the UI can show what
    a number actually means."""
    return asdict(load_config())


@app.get(f"{API_PREFIX}/flights")
def list_flights() -> list[dict]:
    with db() as conn:
        return store.list_flights(conn)


@app.get(f"{API_PREFIX}/flights/{{flight_id}}")
def get_flight(flight_id: int) -> dict:
    with db() as conn:
        record = store.get_flight(conn, flight_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"no flight with id {flight_id}")
    record["source_available"] = store.resolve_source(record) is not None
    return record


@app.get(f"{API_PREFIX}/flights/{{flight_id}}/series")
def get_series(flight_id: int, max_points: int = 4000) -> dict:
    """Fix-level series for the barograph and the track map.

    Re-parsed from the IGC file rather than stored: it costs well under a
    second, keeps the database small, and means the charts always reflect
    the current analysis code rather than whatever was computed at import.

    Long flights are decimated to `max_points` for transport. The vario
    series is reduced by taking the extreme value in each bucket rather
    than the mean, so a brief strong climb survives downsampling instead of
    being averaged into the surrounding glide.
    """
    with db() as conn:
        record = store.get_flight(conn, flight_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"no flight with id {flight_id}")

    source = store.resolve_source(record)
    if source is None:
        raise HTTPException(
            status_code=409,
            detail=(
                f"the IGC file for this flight ({record['source_file']}) is no "
                "longer where it was imported from. Set FLIGHTDEBRIEF_IGC_DIR "
                "to the folder holding it, or re-import."
            ),
        )

    config = load_config()
    flight = parse_igc(source)

    # The same altitude substitution the analysis makes. Without it a log
    # whose pressure channel is a constant zero -- a phone with no
    # barometer, which still claims one in the header -- draws a flat line
    # at zero, and launch/landing detection runs on a signal that never
    # moves. The chart has to agree with the numbers beside it.
    chosen, altitude_source = choose_altitude_source(flight.fixes)
    full = compute_series(chosen, config)
    trim = detect_trim(full, config)
    fixes = chosen.slice(trim.launch_idx, trim.landing_idx)
    series = compute_series(fixes, config)

    # Cache-only: a page request must never wait on a tile download. Import
    # is what populates the cache, so a flight imported normally has its
    # terrain here, and one imported before this feature existed reports
    # terrain_source 'none' until it is re-imported.
    terrain = terrain_mod.profile(
        chosen,
        terrain_mod.ElevationModel(allow_fetch=False),
        had_ground_time=not trim.fell_back,
    ).slice(trim.launch_idx, trim.landing_idx)

    n = len(fixes)
    step = max(1, -(-n // max_points))  # ceil division
    keep = np.arange(0, n, step)

    def pick(values: np.ndarray, decimals: int) -> list:
        return [round(float(v), decimals) for v in values[keep]]

    def pick_maybe_nan(values: np.ndarray, decimals: int) -> list:
        """As pick, but NaN becomes null rather than a NaN literal, which
        is not valid JSON. The gaps are meaningful: they are where the
        elevation model has nothing to say."""
        return [
            None if not np.isfinite(v) else round(float(v), decimals)
            for v in values[keep]
        ]

    elapsed = (fixes.t_s - fixes.t_s[0]).astype(float)

    # Preserve vario extremes through decimation.
    vario = series.vario_ms
    if step > 1:
        buckets = np.array_split(vario, len(keep))
        reduced = [
            float(b[np.argmax(np.abs(b))]) if len(b) else 0.0 for b in buckets
        ]
        vario_out = [round(v, 2) for v in reduced]
    else:
        vario_out = pick(vario, 2)

    return {
        "flight_id": flight_id,
        "n_fixes": n,
        "decimation": step,
        "launch_t_s": int(fixes.t_s[0]),
        "elapsed_s": [int(v) for v in elapsed[keep]],
        "altitude_source": altitude_source,
        "alt_m": pick(fixes.pressure_alt_m, 1),
        "alt_gnss_m": pick(fixes.gnss_alt_m, 1),
        # Altitude on the same datum as ground_elev_m, so the chart can
        # draw the two against one axis. Raw alt_m cannot be used for that:
        # it sits on the 1013.25 hPa datum (or the WGS84 ellipsoid), tens of
        # metres away from the elevation model. Null when there is no
        # terrain to calibrate against.
        "alt_msl_m": (
            pick_maybe_nan(fixes.pressure_alt_m + terrain.offset_m, 1)
            if terrain.source != terrain_mod.NONE
            else None
        ),
        "ground_elev_m": pick_maybe_nan(terrain.ground_elev_m, 1),
        "agl_m": pick_maybe_nan(terrain.agl_m, 1),
        "terrain_source": terrain.source,
        "terrain_closure_m": (
            round(terrain.closure_error_m, 1)
            if np.isfinite(terrain.closure_error_m)
            else None
        ),
        "vario_ms": vario_out,
        "speed_kmh": pick(series.speed_ms * 3.6, 1),
        "turn_rate_deg_s": pick(series.turn_rate_deg_s, 1),
        "lat": pick(fixes.lat, 6),
        "lon": pick(fixes.lon, 6),
        # Index of each kept sample in the full airborne series, so the UI can
        # map a segment's start_idx/end_idx onto these arrays.
        "source_index": [int(i) for i in keep],
    }


# Pooling the logbook re-parses every IGC file and samples the elevation
# model under every fix -- seconds for a season -- while binning the result
# onto a grid costs milliseconds. So the *pooled samples* are what gets
# cached, not the finished grid: changing the square size, the confidence
# bar or the height band then re-bins instantly instead of re-reading every
# flight. Keyed on the flight count, so an import invalidates it.
_pooled_cache: dict[int, heatmap_mod.PooledSamples] = {}


@app.get(f"{API_PREFIX}/heatmap")
def get_heatmap(
    cell_m: float = heatmap_mod.DEFAULT_CELL_M,
    min_flights: int = heatmap_mod.DEFAULT_MIN_FLIGHTS,
    band: str = heatmap_mod.DEFAULT_BAND,
) -> dict:
    """Air-relative lift pooled across every stored flight, on a grid."""
    cell_m = max(50.0, min(cell_m, 1000.0))
    min_flights = max(1, min(min_flights, 50))
    # Clamped above, rejected here. cell_m and min_flights are continuous,
    # so an out-of-range number has a nearest sensible answer; a misspelt
    # band name does not, and quietly serving "all" instead would look
    # like the filter had no effect.
    if band not in heatmap_mod.HEIGHT_BANDS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"unknown height band {band!r}; expected one of "
                f"{', '.join(heatmap_mod.HEIGHT_BANDS)}"
            ),
        )

    with db() as conn:
        n_flights = conn.execute("SELECT COUNT(*) AS n FROM flights").fetchone()["n"]
        pooled = _pooled_cache.get(n_flights)
        if pooled is None:
            pooled = heatmap_mod.collect_samples(conn, load_config())
            _pooled_cache.clear()  # only the current logbook is worth holding
            _pooled_cache[n_flights] = pooled
        result = heatmap_mod.compute_heatmap(
            conn,
            load_config(),
            cell_m=cell_m,
            min_flights=min_flights,
            samples=pooled,
            band=band,
        )

    payload = asdict(result)
    payload["bounds"] = result.bounds
    return payload


# Same caching bargain as the heatmap above: pooling re-analyses every
# flight, which takes a few seconds for a season, while everything the view
# does with the result is instant. Keyed on the flight count, so an import
# invalidates it.
_polar_cache: dict[int, polar_mod.PooledPolar] = {}


@app.get(f"{API_PREFIX}/polar")
def get_polar() -> dict:
    """Sink against airspeed, from whichever flights were flown in still air.

    Returns every flight, rejected ones included. A detector that found calm
    air on a boomy day would be broken, so the rejections are the evidence
    that it is not, and the view shows them rather than hiding them behind
    the result.
    """
    with db() as conn:
        n_flights = conn.execute("SELECT COUNT(*) AS n FROM flights").fetchone()["n"]
        result = _polar_cache.get(n_flights)
        if result is None:
            result = polar_mod.pool_polar(conn, load_config())
            _polar_cache.clear()  # only the current logbook is worth holding
            _polar_cache[n_flights] = result

    # asdict keeps NaN, which is not valid JSON; the report module's cleaner
    # is the one place that conversion is defined, so reuse it rather than
    # writing a second rule for what an uncomputable number serialises to.
    return clean_json(result)


@app.get(f"{API_PREFIX}/trends")
def get_trends() -> dict:
    with db() as conn:
        return store.trends(conn)


@app.post(f"{API_PREFIX}/import")
def import_flights(path: str | None = None) -> dict:
    """Import an IGC file or directory.

    With no path, scans the configured IGC directory. Import is idempotent,
    so re-scanning is safe.
    """
    target = Path(path).expanduser() if path else store.igc_dir()
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"{target} does not exist")

    config = load_config()
    with db() as conn:
        if target.is_dir():
            results, failures = store.import_directory(target, conn, config)
        else:
            try:
                results, failures = [store.import_flight(target, conn, config)], []
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {
        "imported": [
            {"id": r.flight_id, "file": r.source_file, "created": r.created}
            for r in results
        ],
        "failed": [{"file": name, "error": error} for name, error in failures],
    }


@app.delete(f"{API_PREFIX}/flights/{{flight_id}}")
def delete_flight(flight_id: int) -> dict:
    with db() as conn:
        deleted = store.delete_flight(conn, flight_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"no flight with id {flight_id}")
    return {"deleted": flight_id}


@app.get(f"{API_PREFIX}/analyze")
def analyze_path(path: str) -> dict:
    """Analyse a file without storing it. Useful for a quick look before
    deciding to import."""
    target = Path(path).expanduser()
    if not target.exists():
        candidate = store.igc_dir() / target.name
        if not candidate.exists():
            raise HTTPException(status_code=404, detail=f"{path} not found")
        target = candidate
    try:
        return to_dict(analyze(target, load_config()))
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _mount_frontend() -> None:
    """Serve the built frontend, falling back to index.html so client-side
    routes survive a page reload.

    Caching is split deliberately. Vite fingerprints every asset filename
    with a content hash, so those can be cached forever. index.html carries
    the pointer to the current hashes and must never be cached: a stale
    shell loads a stale bundle, which looks exactly like a bug that was
    already fixed.
    """
    dist = frontend_dir()
    if dist is None:
        return

    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    index = dist / "index.html"
    NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate"}

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        candidate = dist / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        if index.is_file():
            return FileResponse(index, headers=NO_CACHE)
        raise HTTPException(status_code=404, detail="frontend not built")


_mount_frontend()

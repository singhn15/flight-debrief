"""SQLite persistence for analysed flights.

Stores computed results, not raw fixes. The IGC files stay the source of
truth: a detail view re-parses the file on demand, which costs well under a
second even for a 96-minute flight. That keeps the database small, keeps
every number reproducible from the original log, and means a schema change
never requires re-importing gigabytes of fix data.

Import is idempotent and keyed on the SHA-256 of the file's contents, so
re-importing the same flight updates its row rather than duplicating it,
and a file that was renamed is recognised as the flight it already was.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .analysis import Analysis, analyze
from .config import Config
from .report import to_dict
from .terrain import ElevationModel

SCHEMA_VERSION = 3

DEFAULT_DB_PATH = Path("flights.db")
DEFAULT_IGC_DIR = Path("raw-igc")


def db_path() -> Path:
    """Where the database lives.

    Environment-driven so the same code runs locally and deployed:
    FLIGHTDEBRIEF_DB overrides the default.
    """
    return Path(os.environ.get("FLIGHTDEBRIEF_DB", DEFAULT_DB_PATH)).expanduser()


def igc_dir() -> Path:
    """Where IGC files are looked up when a stored path has moved."""
    return Path(os.environ.get("FLIGHTDEBRIEF_IGC_DIR", DEFAULT_IGC_DIR)).expanduser()


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS flights (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    content_hash    TEXT    NOT NULL UNIQUE,
    source_path     TEXT    NOT NULL,
    source_file     TEXT    NOT NULL,
    flight_date     TEXT,
    glider          TEXT,
    recorder        TEXT,
    imported_at     TEXT    NOT NULL,

    -- Denormalised headline metrics: these are what the flight list and the
    -- trend charts read, so they get columns rather than living only in the
    -- JSON blob.
    launch_time_utc         TEXT,
    launch_time_local       TEXT,
    airtime_s               REAL,
    launch_alt_m            REAL,
    landing_alt_m           REAL,
    max_alt_m               REAL,
    max_alt_above_launch_m  REAL,
    height_lost_m           REAL,
    total_climb_m           REAL,
    track_length_m          REAL,
    straight_line_m         REAL,
    max_dist_from_launch_m  REAL,
    avg_speed_kmh           REAL,
    baseline_sink_ms        REAL,
    achieved_glide_ratio    REAL,
    climb_time_s            REAL,
    glide_time_s            REAL,
    n_thermals              INTEGER,
    n_turns                 INTEGER,
    n_turns_gained          INTEGER,
    share_of_turns_gaining  REAL,
    n_lift_segments         INTEGER,
    n_worked                INTEGER,
    n_missed                INTEGER,
    conversion_rate         REAL,
    height_gained_worked_m  REAL,
    height_missed_est_m     REAL,
    alt_above_launch_3min_m REAL,
    near_launch_s           REAL,
    wind_speed_kmh          REAL,
    wind_from_deg           REAL,
    wind_confidence         TEXT,
    has_barometer           INTEGER,
    n_warnings              INTEGER,

    -- How many evidence-linked flags fired (schema 3). A count, not the
    -- flags themselves: the list and its index ranges live in
    -- analysis_json, and the flight list only needs to say whether there
    -- is anything to read. Counted the same way n_warnings is, for the
    -- same reason -- the denormalised column is what keeps the logbook
    -- query off the JSON blob.
    n_flags                 INTEGER,

    -- Terrain clearance (schema 2). Heights here are above the ground
    -- rather than above launch, so they need an elevation model; they are
    -- NULL for a flight imported without one.
    terrain_source          TEXT,
    terrain_alt_channel     TEXT,
    terrain_closure_m       REAL,
    launch_elev_m           REAL,
    landing_elev_m          REAL,
    max_agl_m               REAL,
    min_agl_m               REAL,
    median_agl_m            REAL,
    agl_at_3min_m           REAL,

    -- The full analysis, for anything the columns above don't cover.
    analysis_json   TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_flights_date ON flights (flight_date);
CREATE INDEX IF NOT EXISTS idx_flights_launch ON flights (flight_date, launch_time_utc);
"""


@dataclass
class ImportResult:
    flight_id: int
    source_file: str
    created: bool  # False means an existing row was updated


# Statements that bring an older database up to the current SCHEMA_VERSION.
# A fresh database is built from SCHEMA above and skips these entirely; an
# existing one runs every step above its recorded version. Keyed by the
# version each step produces.
MIGRATIONS: dict[int, list[str]] = {
    2: [
        "ALTER TABLE flights ADD COLUMN terrain_source TEXT",
        "ALTER TABLE flights ADD COLUMN terrain_alt_channel TEXT",
        "ALTER TABLE flights ADD COLUMN terrain_closure_m REAL",
        "ALTER TABLE flights ADD COLUMN launch_elev_m REAL",
        "ALTER TABLE flights ADD COLUMN landing_elev_m REAL",
        "ALTER TABLE flights ADD COLUMN max_agl_m REAL",
        "ALTER TABLE flights ADD COLUMN min_agl_m REAL",
        "ALTER TABLE flights ADD COLUMN median_agl_m REAL",
        "ALTER TABLE flights ADD COLUMN agl_at_3min_m REAL",
    ],
    3: [
        # Flags are derived entirely from the stored analysis, so unlike the
        # terrain columns this one *could* be backfilled from analysis_json.
        # It deliberately is not: a row written before flags existed has no
        # flags array in its JSON either, so backfilling would write 0 --
        # indistinguishable from "this flight genuinely has none". NULL
        # until re-import says "not measured", which is the truth.
        "ALTER TABLE flights ADD COLUMN n_flags INTEGER",
    ],
}


def _migrate(conn: sqlite3.Connection, current: int) -> None:
    """Apply every migration above `current`, in order.

    Columns added here stay NULL for flights already in the table: the
    terrain figures need an elevation model, so a row only gains them when
    that flight is re-imported. The web app reports them as unavailable
    rather than guessing.
    """
    for version in sorted(MIGRATIONS):
        if version <= current:
            continue
        for statement in MIGRATIONS[version]:
            conn.execute(statement)
        conn.execute("UPDATE schema_version SET version = ?", (version,))
    conn.commit()


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open the database, creating and migrating the schema if needed."""
    target = Path(path) if path else db_path()
    if target.parent != Path("") and not target.parent.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    row = conn.execute("SELECT version FROM schema_version").fetchone()
    if row is None:
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))
        conn.commit()
    elif row["version"] < SCHEMA_VERSION:
        _migrate(conn, row["version"])
    return conn


def content_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _columns(analysis: Analysis, path: Path) -> dict:
    m = analysis.metrics
    seg = analysis.segments
    ts = seg.turn_summary
    osum = analysis.opportunities.summary
    w = analysis.wind
    tr = analysis.terrain

    def clean(value):
        """SQLite has no NaN; store it as NULL so queries can filter it."""
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return None
        return value

    return {
        "content_hash": content_hash(path),
        "source_path": str(Path(path).resolve()),
        "source_file": analysis.source_file,
        "flight_date": analysis.date,
        "glider": analysis.glider,
        "recorder": analysis.recorder,
        "imported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "launch_time_utc": m.launch_time_utc,
        "launch_time_local": m.launch_time_local,
        "airtime_s": clean(m.airtime_s),
        "launch_alt_m": clean(m.launch_alt_m),
        "landing_alt_m": clean(m.landing_alt_m),
        "max_alt_m": clean(m.max_alt_m),
        "max_alt_above_launch_m": clean(m.max_alt_above_launch_m),
        "height_lost_m": clean(m.height_lost_pressure_m),
        "total_climb_m": clean(m.total_climb_m),
        "track_length_m": clean(m.track_length_m),
        "straight_line_m": clean(m.straight_line_m),
        "max_dist_from_launch_m": clean(m.max_dist_from_launch_m),
        "avg_speed_kmh": clean(m.avg_speed_kmh),
        "baseline_sink_ms": clean(m.baseline_sink_ms),
        "achieved_glide_ratio": clean(seg.glide.achieved_glide_ratio),
        "climb_time_s": clean(seg.climb_time_s),
        "glide_time_s": clean(seg.glide.glide_time_s),
        "n_thermals": len(seg.thermals),
        "n_turns": ts.n_turns,
        "n_turns_gained": ts.n_gained,
        "share_of_turns_gaining": clean(ts.share_of_turns_gaining),
        "n_lift_segments": len(seg.lift),
        "n_worked": osum.n_worked,
        "n_missed": osum.n_missed,
        "conversion_rate": clean(osum.conversion_rate),
        "height_gained_worked_m": clean(osum.height_gained_worked_m),
        "height_missed_est_m": clean(osum.height_missed_estimate_m),
        "alt_above_launch_3min_m": clean(m.alt_above_launch_at_3min_m),
        "near_launch_s": clean(m.near_launch_s),
        "wind_speed_kmh": clean(w.speed_kmh),
        "wind_from_deg": clean(w.from_deg),
        "wind_confidence": w.confidence,
        "has_barometer": int(analysis.has_barometer),
        "n_warnings": len(analysis.warnings),
        "n_flags": len(analysis.flags),
        "terrain_source": tr.source,
        "terrain_alt_channel": tr.altitude_channel,
        "terrain_closure_m": clean(tr.closure_error_m),
        "launch_elev_m": clean(tr.launch_elev_m),
        "landing_elev_m": clean(tr.landing_elev_m),
        "max_agl_m": clean(tr.max_agl_m),
        "min_agl_m": clean(tr.min_agl_m),
        "median_agl_m": clean(tr.median_agl_m),
        "agl_at_3min_m": clean(tr.agl_at_3min_m),
        "analysis_json": json.dumps(to_dict(analysis)),
    }


def import_flight(
    path: str | Path,
    conn: sqlite3.Connection,
    config: Config | None = None,
    elevation: ElevationModel | None = None,
) -> ImportResult:
    """Analyse an IGC file and store the result.

    Re-importing the same file content updates the existing row instead of
    creating a duplicate, so this is safe to run over a whole directory
    repeatedly.

    Import is the one step allowed to reach the network: it downloads any
    elevation tile the track needs and leaves it in the on-disk cache, so
    the web app -- which re-derives series on every request -- reads terrain
    locally and never blocks on a fetch while serving a page.
    """
    path = Path(path)
    analysis = analyze(path, config or Config(), elevation or ElevationModel())
    values = _columns(analysis, path)

    existing = conn.execute(
        "SELECT id FROM flights WHERE content_hash = ?", (values["content_hash"],)
    ).fetchone()

    if existing:
        assignments = ", ".join(f"{k} = :{k}" for k in values if k != "content_hash")
        conn.execute(
            f"UPDATE flights SET {assignments} WHERE content_hash = :content_hash",
            values,
        )
        conn.commit()
        return ImportResult(existing["id"], values["source_file"], created=False)

    columns = ", ".join(values)
    placeholders = ", ".join(f":{k}" for k in values)
    cursor = conn.execute(
        f"INSERT INTO flights ({columns}) VALUES ({placeholders})", values
    )
    conn.commit()
    return ImportResult(int(cursor.lastrowid), values["source_file"], created=True)


def import_directory(
    directory: str | Path,
    conn: sqlite3.Connection,
    config: Config | None = None,
    elevation: ElevationModel | None = None,
) -> tuple[list[ImportResult], list[tuple[str, str]]]:
    """Import every .igc file in a directory.

    Returns the successful imports and a list of (filename, error) for any
    that failed, so one unreadable file doesn't abort the batch.

    One elevation model is shared across the batch, so a season flown from
    the same site downloads its tile once rather than once per flight.
    """
    results: list[ImportResult] = []
    failures: list[tuple[str, str]] = []
    elevation = elevation or ElevationModel()
    for path in sorted(Path(directory).glob("*.igc")):
        try:
            results.append(import_flight(path, conn, config, elevation))
        except (OSError, ValueError) as exc:
            failures.append((path.name, str(exc)))
    return results, failures


# --- queries ------------------------------------------------------------

# Everything except the JSON blob: what the flight list and trends need.
_SUMMARY_COLUMNS = """
    id, source_file, flight_date, glider, launch_time_utc, launch_time_local,
    airtime_s, launch_alt_m, landing_alt_m, max_alt_m, max_alt_above_launch_m,
    height_lost_m, total_climb_m, track_length_m, straight_line_m,
    max_dist_from_launch_m, avg_speed_kmh, baseline_sink_ms,
    achieved_glide_ratio, climb_time_s, glide_time_s, n_thermals, n_turns,
    n_turns_gained, share_of_turns_gaining, n_lift_segments, n_worked,
    n_missed, conversion_rate, height_gained_worked_m, height_missed_est_m,
    alt_above_launch_3min_m, near_launch_s, wind_speed_kmh, wind_from_deg,
    wind_confidence, has_barometer, n_warnings, n_flags, imported_at,
    terrain_source, terrain_alt_channel, terrain_closure_m, launch_elev_m,
    landing_elev_m, max_agl_m, min_agl_m, median_agl_m, agl_at_3min_m
"""


def list_flights(conn: sqlite3.Connection) -> list[dict]:
    """All flights, newest first, without the heavy JSON payload."""
    rows = conn.execute(
        f"SELECT {_SUMMARY_COLUMNS} FROM flights "
        "ORDER BY flight_date DESC, launch_time_utc DESC"
    ).fetchall()
    return [dict(row) for row in rows]


def get_flight(conn: sqlite3.Connection, flight_id: int) -> dict | None:
    """One flight including its full stored analysis."""
    row = conn.execute(
        f"SELECT {_SUMMARY_COLUMNS}, source_path, analysis_json "
        "FROM flights WHERE id = ?",
        (flight_id,),
    ).fetchone()
    if row is None:
        return None
    record = dict(row)
    record["analysis"] = json.loads(record.pop("analysis_json"))
    return record


def resolve_source(record: dict) -> Path | None:
    """Find the IGC file for a stored flight.

    Tries the recorded absolute path first, then the configured IGC
    directory by filename -- so moving the whole folder doesn't orphan every
    flight. Returns None if the file can't be found, letting callers fall
    back to the stored analysis instead of failing.
    """
    stored = Path(record["source_path"]) if record.get("source_path") else None
    if stored and stored.exists():
        return stored
    candidate = igc_dir() / record["source_file"]
    return candidate if candidate.exists() else None


def delete_flight(conn: sqlite3.Connection, flight_id: int) -> bool:
    cursor = conn.execute("DELETE FROM flights WHERE id = ?", (flight_id,))
    conn.commit()
    return cursor.rowcount > 0


# Metrics worth watching across a season. Keys are column names; values are
# how to present them.
#
# Every entry here has to be comparable between a 16-minute flight and a
# 96-minute one. That rules out raw counts: `n_missed` was dropped because
# it rises with airtime and thermal activity regardless of how well the
# pilot flew, which made it read as a worsening trend when it was really
# just measuring longer flights. `conversion_rate` is the same information
# normalised, and stays.
# `digits` is the display precision. It is declared rather than guessed
# from the unit: a unitless metric is not necessarily a whole number, and
# rounding the glide ratio to "9" throws away the difference between a
# good day and a bad one.
TREND_METRICS: dict[str, dict] = {
    "airtime_s": {"label": "Airtime", "unit": "min", "better": "higher", "digits": 0},
    "max_alt_above_launch_m": {"label": "Height above launch", "unit": "m", "better": "higher", "digits": 0},
    "total_climb_m": {"label": "Total climb", "unit": "m", "better": "higher", "digits": 0},
    "share_of_turns_gaining": {"label": "Turns that gained", "unit": "%", "better": "higher", "digits": 0},
    "conversion_rate": {"label": "Lift converted", "unit": "%", "better": "higher", "digits": 0},
    "achieved_glide_ratio": {"label": "Achieved glide ratio", "unit": "", "better": "higher", "digits": 2},
    "baseline_sink_ms": {"label": "Neutral-glide sink", "unit": "m/s", "better": "higher", "digits": 2},
    "track_length_m": {"label": "Track length", "unit": "km", "better": "higher", "digits": 1},
    "alt_above_launch_3min_m": {"label": "Height vs launch at 3 min", "unit": "m", "better": "higher", "digits": 0},
}


def trends(conn: sqlite3.Connection) -> dict:
    """Per-flight trend series, oldest first.

    Returns the metric definitions alongside the data so the frontend
    doesn't hardcode labels and units that live here.
    """
    columns = ", ".join(TREND_METRICS)
    rows = conn.execute(
        f"SELECT id, source_file, flight_date, launch_time_local, {columns} "
        "FROM flights ORDER BY flight_date ASC, launch_time_utc ASC"
    ).fetchall()
    return {
        "metrics": TREND_METRICS,
        "flights": [dict(row) for row in rows],
    }

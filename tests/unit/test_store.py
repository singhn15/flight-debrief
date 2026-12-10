"""SQLite persistence.

The important behaviours: importing is idempotent (so a cron job or a
re-scan can't duplicate flights), the headline metrics are queryable as
columns rather than only inside JSON, and NaN never reaches the database
where it would break comparisons.
"""
from __future__ import annotations

import json
import math
import sqlite3

import pytest

from flightdebrief import store
from flightdebrief.config import Config


@pytest.fixture
def conn(tmp_path):
    connection = store.connect(tmp_path / "test.db")
    yield connection
    connection.close()


def test_connect_creates_the_schema(tmp_path):
    conn = store.connect(tmp_path / "new.db")
    tables = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    assert "flights" in tables
    assert "schema_version" in tables
    version = conn.execute("SELECT version FROM schema_version").fetchone()["version"]
    assert version == store.SCHEMA_VERSION


def test_an_older_database_is_migrated_rather_than_rebuilt(tmp_path):
    """A logbook from a previous release has to keep its rows.

    Built here by taking the current schema and removing the column the
    latest migration adds, which is the only way to get a genuine
    pre-migration database once SCHEMA has moved on. The row written before
    the migration must survive it, and must read NULL for the new column --
    "not measured", which is not the same as zero. That distinction is why
    the migration does not try to backfill: a flight imported before flags
    existed has no flags in its stored JSON either, so a backfill would
    write 0 and the UI would show a confident "no flags" for a flight
    nothing ever looked at.
    """
    db = tmp_path / "old.db"
    legacy = store.SCHEMA.replace("    n_flags                 INTEGER,\n", "")
    assert legacy != store.SCHEMA, (
        "n_flags is no longer the newest column, so this no longer builds a "
        "pre-migration database"
    )

    conn = sqlite3.connect(db)
    conn.executescript(legacy)
    conn.execute("INSERT INTO schema_version (version) VALUES (2)")
    conn.execute(
        "INSERT INTO flights (content_hash, source_path, source_file, "
        "imported_at, analysis_json) VALUES ('abc', '/p.igc', 'p.igc', 'now', '{}')"
    )
    conn.commit()
    conn.close()

    migrated = store.connect(db)
    version = migrated.execute(
        "SELECT version FROM schema_version"
    ).fetchone()[0]
    assert version == store.SCHEMA_VERSION

    row = migrated.execute(
        "SELECT source_file, n_flags FROM flights"
    ).fetchone()
    assert row["source_file"] == "p.igc", "the existing row was lost"
    assert row["n_flags"] is None
    migrated.close()


def test_flag_count_is_stored_alongside_the_warning_count(conn, sample_flight):
    """The flight list reads counts as columns, not out of the JSON blob.

    Checked against the analysis rather than against a frozen number, so
    this follows a threshold change instead of breaking on one.
    """
    from flightdebrief.analysis import analyze

    flight_id = store.import_flight(sample_flight, conn).flight_id
    expected = len(analyze(sample_flight, Config()).flags)

    summary = store.list_flights(conn)[0]
    assert summary["n_flags"] == expected

    record = store.get_flight(conn, flight_id)
    assert len(record["analysis"]["flags"]) == expected
    # The column is a count; the evidence pointers only exist in the JSON,
    # which is what the detail page reads.
    for flag in record["analysis"]["flags"]:
        assert flag["evidence"], f"{flag['rule']} stored without evidence"


def test_connect_creates_parent_directories(tmp_path):
    nested = tmp_path / "a" / "b" / "flights.db"
    store.connect(nested)
    assert nested.exists()


def test_db_path_follows_the_environment(monkeypatch):
    """Env-driven so the same code runs locally and deployed."""
    monkeypatch.setenv("FLIGHTDEBRIEF_DB", "/tmp/custom-flights.db")
    assert str(store.db_path()) == "/tmp/custom-flights.db"
    monkeypatch.delenv("FLIGHTDEBRIEF_DB")
    assert store.db_path() == store.DEFAULT_DB_PATH


def test_import_stores_a_flight(conn, sample_flight):
    result = store.import_flight(sample_flight, conn)
    assert result.created
    assert result.source_file == sample_flight.name

    flights = store.list_flights(conn)
    assert len(flights) == 1
    assert flights[0]["flight_date"] == "2026-11-11"
    assert flights[0]["glider"] == "Ozone/Geo 6"
    assert flights[0]["airtime_s"] == pytest.approx(702, abs=5)


def test_reimporting_the_same_file_updates_rather_than_duplicates(conn, sample_flight):
    """Keyed on file content, so re-scanning a directory is safe."""
    first = store.import_flight(sample_flight, conn)
    second = store.import_flight(sample_flight, conn)
    assert second.created is False
    assert second.flight_id == first.flight_id
    assert len(store.list_flights(conn)) == 1


def test_a_renamed_file_is_recognised_as_the_same_flight(conn, sample_flight, tmp_path):
    """Identity is the file's contents, not its name."""
    store.import_flight(sample_flight, conn)
    renamed = tmp_path / "some-other-name.igc"
    renamed.write_bytes(sample_flight.read_bytes())
    result = store.import_flight(renamed, conn)
    assert result.created is False
    assert len(store.list_flights(conn)) == 1


def test_import_directory_reports_failures_without_aborting(conn, tmp_path, sample_flight):
    """One bad file must not lose the rest of the batch."""
    (tmp_path / "good.igc").write_bytes(sample_flight.read_bytes())
    (tmp_path / "bad.igc").write_text("this is not an IGC file\n")
    results, failures = store.import_directory(tmp_path, conn)
    assert len(results) == 1
    assert len(failures) == 1
    assert failures[0][0] == "bad.igc"


def test_get_flight_returns_the_full_analysis(conn, sample_flight):
    flight_id = store.import_flight(sample_flight, conn).flight_id
    record = store.get_flight(conn, flight_id)
    assert record is not None
    assert "analysis" in record
    assert set(record["analysis"]) >= {"metrics", "segments", "opportunities", "wind"}
    assert record["analysis"]["metrics"]["airtime_s"] == pytest.approx(702, abs=5)


def test_get_flight_of_an_unknown_id_is_none(conn):
    assert store.get_flight(conn, 999) is None


def test_delete_flight(conn, sample_flight):
    flight_id = store.import_flight(sample_flight, conn).flight_id
    assert store.delete_flight(conn, flight_id) is True
    assert store.list_flights(conn) == []
    assert store.delete_flight(conn, flight_id) is False


def test_nan_is_stored_as_null_not_nan(conn, sample_flight):
    """SQLite has no NaN. Storing one would silently break every
    comparison, so it has to become NULL."""
    store.import_flight(sample_flight, conn)
    row = conn.execute(
        "SELECT share_of_turns_gaining, conversion_rate, achieved_glide_ratio "
        "FROM flights"
    ).fetchone()
    for key in row.keys():
        value = row[key]
        assert value is None or not math.isnan(value), f"{key} stored as NaN"


def test_stored_json_is_valid_json(conn, sample_flight):
    store.import_flight(sample_flight, conn)
    raw = conn.execute("SELECT analysis_json FROM flights").fetchone()[0]
    # Fails on NaN/Infinity, which are not valid JSON.
    assert json.loads(raw)


def test_flights_are_listed_newest_first(conn):
    """The flight list should open on the most recent flight."""
    results, _ = store.import_directory("raw-igc", conn)
    if len(results) < 2:
        pytest.skip("needs at least two real flights")
    dates = [f["flight_date"] for f in store.list_flights(conn)]
    assert dates == sorted(dates, reverse=True)


def test_trends_are_oldest_first_with_metric_definitions(conn):
    """Charts read left to right, and the labels/units live here rather
    than being hardcoded in the frontend."""
    results, _ = store.import_directory("raw-igc", conn)
    if not results:
        pytest.skip("needs real flights")
    payload = store.trends(conn)

    dates = [f["flight_date"] for f in payload["flights"]]
    assert dates == sorted(dates)
    assert "airtime_s" in payload["metrics"]
    assert payload["metrics"]["conversion_rate"]["unit"] == "%"
    # Every declared trend metric must actually be selected.
    for key in payload["metrics"]:
        assert key in payload["flights"][0], f"{key} declared but not queried"


def test_resolve_source_finds_a_moved_folder(conn, sample_flight, monkeypatch, tmp_path):
    """Moving the IGC folder shouldn't orphan every stored flight."""
    store.import_flight(sample_flight, conn)
    record = store.get_flight(conn, 1)

    # The recorded absolute path still works.
    assert store.resolve_source(record) == sample_flight.resolve()

    # Now pretend the original path is gone but the file exists elsewhere.
    moved_dir = tmp_path / "elsewhere"
    moved_dir.mkdir()
    (moved_dir / sample_flight.name).write_bytes(sample_flight.read_bytes())
    record["source_path"] = str(tmp_path / "gone" / sample_flight.name)
    monkeypatch.setenv("FLIGHTDEBRIEF_IGC_DIR", str(moved_dir))
    assert store.resolve_source(record) == moved_dir / sample_flight.name


def test_resolve_source_returns_none_when_the_file_is_gone(conn, sample_flight, monkeypatch, tmp_path):
    """Callers fall back to the stored analysis rather than failing."""
    store.import_flight(sample_flight, conn)
    record = store.get_flight(conn, 1)
    record["source_path"] = str(tmp_path / "nowhere.igc")
    monkeypatch.setenv("FLIGHTDEBRIEF_IGC_DIR", str(tmp_path / "also-nowhere"))
    assert store.resolve_source(record) is None


def test_config_overrides_reach_the_stored_analysis(conn, sample_flight):
    tight = Config(turn_rate_threshold_deg_s=20.0)
    store.import_flight(sample_flight, conn, tight)
    strict_turns = store.list_flights(conn)[0]["n_turns"]

    store.import_flight(sample_flight, conn, Config())
    default_turns = store.list_flights(conn)[0]["n_turns"]

    assert strict_turns < default_turns
"""CLI behaviour: exit codes, output modes, and the store commands."""
from __future__ import annotations

import json

import pytest

from flightdebrief.cli import _trend_direction, main


@pytest.fixture
def db(tmp_path):
    return tmp_path / "cli.db"


def run(argv, capsys) -> tuple[int, str, str]:
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# --- analyze ------------------------------------------------------------


def test_analyze_prints_a_text_report(capsys, sample_flight):
    code, out, _ = run(["analyze", str(sample_flight)], capsys)
    assert code == 0
    assert "FLIGHT DEBRIEF" in out
    assert "LIFT WORKED VS MISSED" in out


def test_analyze_json_is_parseable(capsys, sample_flight):
    code, out, _ = run(["analyze", str(sample_flight), "--json"], capsys)
    assert code == 0
    payload = json.loads(out)
    assert payload["metrics"]["airtime_s"] > 0
    assert "opportunities" in payload


def test_analyze_of_a_missing_file_exits_nonzero(capsys, tmp_path):
    code, _, err = run(["analyze", str(tmp_path / "nope.igc")], capsys)
    assert code == 1
    assert "error:" in err


def test_analyze_json_mode_reports_errors_as_json(capsys, tmp_path):
    """A scripted caller shouldn't have to parse stderr."""
    code, out, _ = run(["analyze", str(tmp_path / "nope.igc"), "--json"], capsys)
    assert code == 1
    assert "error" in json.loads(out)


def test_analyze_rejects_an_unknown_config_field(capsys, sample_flight, tmp_path):
    config = tmp_path / "bad.toml"
    config.write_text("not_a_real_threshold = 1\n")
    code, _, err = run(
        ["analyze", str(sample_flight), "--config", str(config)], capsys
    )
    assert code == 1
    assert "Unknown config field" in err


# --- import / list / trends ---------------------------------------------


def test_import_a_single_file(capsys, sample_flight, db):
    code, out, _ = run(["import", str(sample_flight), "--db", str(db)], capsys)
    assert code == 0
    assert "imported" in out


def test_import_a_directory(capsys, db, sample_flight):
    code, out, _ = run(["import", str(sample_flight.parent), "--db", str(db)], capsys)
    assert code == 0
    assert "flight(s) stored" in out


def test_import_is_idempotent(capsys, sample_flight, db):
    run(["import", str(sample_flight), "--db", str(db)], capsys)
    code, out, _ = run(["import", str(sample_flight), "--db", str(db)], capsys)
    assert code == 0
    assert "updated" in out

    _, listing, _ = run(["list", "--db", str(db), "--json"], capsys)
    assert len(json.loads(listing)) == 1


def test_list_on_an_empty_database_is_not_an_error(capsys, db):
    code, out, _ = run(["list", "--db", str(db)], capsys)
    assert code == 0
    assert "no flights stored yet" in out


def test_list_shows_imported_flights(capsys, sample_flight, db):
    run(["import", str(sample_flight), "--db", str(db)], capsys)
    code, out, _ = run(["list", "--db", str(db)], capsys)
    assert code == 0
    assert "2026-11-11" in out
    assert "1 flight(s)" in out


def test_trends_on_an_empty_database_is_not_an_error(capsys, db):
    code, out, _ = run(["trends", "--db", str(db)], capsys)
    assert code == 0
    assert "no flights stored yet" in out


def test_trends_json_carries_metric_definitions(capsys, sample_flight, db):
    run(["import", str(sample_flight.parent), "--db", str(db)], capsys)
    code, out, _ = run(["trends", "--db", str(db), "--json"], capsys)
    assert code == 0
    payload = json.loads(out)
    assert payload["metrics"]["airtime_s"]["label"] == "Airtime"
    assert payload["flights"]


def test_trends_text_lists_every_metric(capsys, sample_flight, db):
    run(["import", str(sample_flight.parent), "--db", str(db)], capsys)
    code, out, _ = run(["trends", "--db", str(db)], capsys)
    assert code == 0
    assert "Lift converted" in out
    assert "Achieved glide ratio" in out


# --- trend direction ----------------------------------------------------


def test_trend_needs_more_than_two_points():
    assert _trend_direction([1.0, 5.0], "higher") == ""


def test_a_change_smaller_than_the_scatter_is_not_a_trend():
    """Five noisy flights with no real direction. Reporting 'improving' off
    two endpoints would be the easy mistake here."""
    noisy = [43.0, 12.0, 28.0, 96.0, 18.0]
    assert _trend_direction(noisy, "higher") == "no clear trend"


def test_a_clear_rise_is_reported_as_improving():
    assert _trend_direction([10.0, 20.0, 30.0, 40.0, 50.0], "higher") == "↑ improving"


def test_a_clear_rise_in_a_lower_is_better_metric_is_declining():
    assert _trend_direction([10.0, 20.0, 30.0, 40.0, 50.0], "lower") == "↑ declining"


def test_a_clear_fall_is_reported_both_ways():
    falling = [50.0, 40.0, 30.0, 20.0, 10.0]
    assert _trend_direction(falling, "higher") == "↓ declining"
    assert _trend_direction(falling, "lower") == "↓ improving"


def test_a_flat_series_has_no_trend():
    assert _trend_direction([5.0, 5.0, 5.0, 5.0], "higher") == "no clear trend"

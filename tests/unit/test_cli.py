"""CLI behaviour: exit codes, output modes, and the store commands."""
from __future__ import annotations

import json
import pathlib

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
    assert _trend_direction([1.0, 5.0], "higher") == "too few points"


def test_three_points_cannot_establish_a_trend():
    """The bug this replaced: comparing the slope against the spread of the
    values called almost any three-point series 'improving'. One degree of
    freedom needs t = 12.7, which a gentle slope never reaches."""
    assert _trend_direction([33.0, 33.0, 38.0], "higher") == "not enough flights yet"
    assert _trend_direction([7.41, 8.19, 8.52], "higher") == "not enough flights yet"


def test_a_noisy_series_has_no_trend_however_long():
    airtime = [
        26, 48, 20, 22, 28, 16, 70, 11, 43, 12, 28, 96, 18, 18,
        42, 23, 22, 21, 20, 16, 29, 93, 42, 35, 23, 23, 50, 41,
    ]
    assert _trend_direction([float(v) for v in airtime], "higher") == "no clear trend"


def test_a_real_rise_over_many_points_is_reported():
    glide = [
        8.32, 6.69, 6.50, 7.48, 7.48, 7.89, 7.48, 6.98, 8.82, 7.79,
        8.21, 8.55, 7.79, 8.03, 7.97, 7.25, 8.68, 9.05, 8.74, 8.73,
        8.04, 10.06, 8.36, 8.10, 7.99, 7.84, 9.03, 8.69,
    ]
    assert _trend_direction(glide, "higher") == "↑ improving"
    assert _trend_direction(glide, "lower") == "↑ declining"


def test_a_clear_fall_is_reported_both_ways():
    falling = [50.0, 44.0, 41.0, 36.0, 30.0, 26.0, 19.0, 14.0, 11.0, 5.0]
    assert _trend_direction(falling, "higher") == "↓ declining"
    assert _trend_direction(falling, "lower") == "↓ improving"


def test_a_flat_series_does_not_divide_by_zero():
    assert _trend_direction([5.0] * 6, "higher") == "no clear trend"


def test_short_series_say_not_yet_rather_than_no():
    """Below six points the message should invite more flying rather than
    imply the metric is flat."""
    assert _trend_direction([1.0, 3.0, 2.0, 4.0], "higher") == "not enough flights yet"
    assert (
        _trend_direction([1.0, 3.0, 2.0, 4.0, 3.0, 5.0, 4.0, 6.0], "higher")
        != "not enough flights yet"
    )


def test_the_cli_and_the_web_agree_on_the_rule():
    """Both implement the same t-test; if they drift, one of them will tell
    the pilot something the other denies."""
    source = (
        pathlib.Path(__file__).resolve().parents[2]
        / "frontend"
        / "src"
        / "trends.ts"
    )
    if not source.exists():
        pytest.skip("frontend not present")
    text = source.read_text()
    for df, critical in [(1, "12.71"), (2, "4.30"), (10, "2.23")]:
        assert f"{df}: {critical}" in text, f"df {df} critical value drifted"

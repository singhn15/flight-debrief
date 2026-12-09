"""The CLI, which is now just two commands.

Everything that used to render a report in the terminal lives in the web
app. What remains is bootstrapping a logbook and starting the server, so
these tests cover import behaviour and the shape of the command surface.
"""
from __future__ import annotations

import json

import pytest

from flightdebrief.cli import build_parser, main


@pytest.fixture
def db(tmp_path):
    return tmp_path / "cli.db"


def run(argv, capsys) -> tuple[int, str, str]:
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# --- the command surface ------------------------------------------------


def test_only_serve_and_import_remain():
    """The reporting commands moved into the web app. If one comes back it
    should be a deliberate choice, not an accident."""
    parser = build_parser()
    actions = [a for a in parser._actions if hasattr(a, "choices") and a.choices]
    commands = set(actions[0].choices)
    assert commands == {"serve", "import"}


def test_a_removed_command_fails_clearly(capsys):
    with pytest.raises(SystemExit):
        main(["trends"])
    assert "invalid choice" in capsys.readouterr().err


# --- import -------------------------------------------------------------


def test_import_a_single_file(capsys, sample_flight, db):
    code, out, _ = run(["import", str(sample_flight), "--db", str(db)], capsys)
    assert code == 0
    assert "imported" in out
    assert "flightdebrief serve" in out, "should point at where to read it"


def test_import_a_directory(capsys, db, sample_flight):
    code, out, _ = run(["import", str(sample_flight.parent), "--db", str(db)], capsys)
    assert code == 0
    assert "flight(s) stored" in out


def test_import_is_idempotent(capsys, sample_flight, db):
    run(["import", str(sample_flight), "--db", str(db)], capsys)
    code, out, _ = run(["import", str(sample_flight), "--db", str(db)], capsys)
    assert code == 0
    assert "updated" in out

    _, json_out, _ = run(
        ["import", str(sample_flight), "--db", str(db), "--json"], capsys
    )
    payload = json.loads(json_out)
    assert len(payload["imported"]) == 1
    assert payload["imported"][0]["created"] is False


def test_import_reports_a_bad_file_without_losing_the_batch(
    capsys, db, sample_flight, tmp_path
):
    (tmp_path / "good.igc").write_bytes(sample_flight.read_bytes())
    (tmp_path / "bad.igc").write_text("not an IGC file\n")
    code, out, err = run(["import", str(tmp_path), "--db", str(db)], capsys)
    assert code == 0
    assert "imported" in out
    assert "bad.igc" in err


def test_import_of_a_missing_file_exits_nonzero(capsys, tmp_path, db):
    code, _, err = run(
        ["import", str(tmp_path / "nope.igc"), "--db", str(db)], capsys
    )
    assert code == 1
    assert "error:" in err


def test_import_json_mode_reports_errors_as_json(capsys, tmp_path, db):
    """A scripted caller shouldn't have to parse stderr."""
    code, out, _ = run(
        ["import", str(tmp_path / "nope.igc"), "--db", str(db), "--json"], capsys
    )
    assert code == 1
    assert "error" in json.loads(out)


def test_import_rejects_an_unknown_config_field(capsys, sample_flight, tmp_path, db):
    config = tmp_path / "bad.toml"
    config.write_text("not_a_real_threshold = 1\n")
    code, _, err = run(
        ["import", str(sample_flight), "--db", str(db), "--config", str(config)],
        capsys,
    )
    assert code == 1
    assert "Unknown config field" in err


def test_a_config_override_reaches_the_stored_analysis(
    capsys, sample_flight, tmp_path, db
):
    config = tmp_path / "strict.toml"
    config.write_text("turn_rate_threshold_deg_s = 20.0\n")
    run(
        ["import", str(sample_flight), "--db", str(db), "--config", str(config)],
        capsys,
    )

    from flightdebrief import store

    conn = store.connect(db)
    strict = store.list_flights(conn)[0]["n_turns"]

    run(["import", str(sample_flight), "--db", str(db)], capsys)
    default = store.list_flights(conn)[0]["n_turns"]
    assert strict < default

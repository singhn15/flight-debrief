"""The JSON API.

The API is a renderer over stored results, so these tests focus on the
contract the frontend depends on: shapes, status codes, and the two things
that are easy to get wrong — decimation of long flights, and what happens
when an IGC file has moved since import.
"""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="web extra not installed")

from fastapi.testclient import TestClient  # noqa: E402

from flightdebrief.web import api as web_api  # noqa: E402

from ..conftest import RAW_IGC, REAL_FLIGHTS  # noqa: E402


@pytest.fixture(scope="session")
def seeded_db(tmp_path_factory):
    """Analyse the real flights once per session, not once per test.

    Analysis is the expensive part; each test then gets a private copy of
    the resulting database file so it can still delete and re-import freely.
    """
    from flightdebrief import store

    path = tmp_path_factory.mktemp("seed") / "seed.db"
    conn = store.connect(path)
    results, _ = store.import_directory(RAW_IGC, conn)
    conn.close()
    if not results:
        pytest.skip(f"no IGC files in {RAW_IGC}")
    return path


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_db):
    """A client backed by a private copy of the seeded database."""
    private = tmp_path / "api.db"
    private.write_bytes(seeded_db.read_bytes())
    monkeypatch.setenv("FLIGHTDEBRIEF_DB", str(private))
    monkeypatch.setenv("FLIGHTDEBRIEF_IGC_DIR", str(RAW_IGC))
    with TestClient(web_api.app) as test_client:
        yield test_client


@pytest.fixture
def empty_client(tmp_path, monkeypatch):
    monkeypatch.setenv("FLIGHTDEBRIEF_DB", str(tmp_path / "empty.db"))
    monkeypatch.setenv("FLIGHTDEBRIEF_IGC_DIR", str(tmp_path / "no-igc-here"))
    with TestClient(web_api.app) as test_client:
        yield test_client


# --- health and config --------------------------------------------------


def test_health_reports_the_environment(client):
    payload = client.get("/api/health").json()
    assert payload["status"] == "ok"
    assert payload["flights"] == len(REAL_FLIGHTS)
    assert "api.db" in payload["db"]


def test_health_works_on_an_empty_database(empty_client):
    assert empty_client.get("/api/health").json()["flights"] == 0


def test_config_exposes_the_thresholds(client):
    config = client.get("/api/config").json()
    assert config["turn_rate_threshold_deg_s"] == 4.0
    assert config["missed_lift_margin_ms"] == 0.6
    # Kept distinct on purpose; the UI shows both.
    assert config["baseline_straight_turn_rate_deg_s"] == 8.0


# --- import -------------------------------------------------------------


def test_import_is_idempotent(client):
    payload = client.post("/api/import").json()
    assert len(payload["imported"]) == len(REAL_FLIGHTS)
    assert all(not row["created"] for row in payload["imported"])
    assert len(client.get("/api/flights").json()) == len(REAL_FLIGHTS)


def test_import_of_a_missing_path_is_404(client):
    assert client.post("/api/import", params={"path": "/nope/nowhere"}).status_code == 404


def test_import_of_an_unanalysable_file_is_422(client, tmp_path):
    bad = tmp_path / "bad.igc"
    bad.write_text("not an IGC file\n")
    response = client.post("/api/import", params={"path": str(bad)})
    assert response.status_code == 422


# --- flights ------------------------------------------------------------


def test_flights_are_listed_newest_first(client):
    flights = client.get("/api/flights").json()
    dates = [f["flight_date"] for f in flights]
    assert dates == sorted(dates, reverse=True)
    assert flights[0]["glider"] == "Ozone/Geo 6"


def test_flight_detail_carries_the_full_analysis(client):
    flight_id = client.get("/api/flights").json()[0]["id"]
    payload = client.get(f"/api/flights/{flight_id}").json()
    assert payload["source_available"] is True
    assert set(payload["analysis"]) >= {
        "metrics",
        "segments",
        "opportunities",
        "wind",
        "warnings",
    }


def test_unknown_flight_is_404(client):
    assert client.get("/api/flights/9999").status_code == 404


def test_delete_removes_a_flight(client):
    flight_id = client.get("/api/flights").json()[0]["id"]
    assert client.delete(f"/api/flights/{flight_id}").status_code == 200
    assert client.get(f"/api/flights/{flight_id}").status_code == 404
    assert client.delete(f"/api/flights/{flight_id}").status_code == 404


# --- series -------------------------------------------------------------


def test_series_arrays_are_all_the_same_length(client):
    """The frontend zips these together; a length mismatch would silently
    misalign the barograph from the map."""
    flight_id = client.get("/api/flights").json()[0]["id"]
    series = client.get(f"/api/flights/{flight_id}/series").json()
    keys = [
        "elapsed_s",
        "alt_m",
        "alt_gnss_m",
        "vario_ms",
        "speed_kmh",
        "turn_rate_deg_s",
        "lat",
        "lon",
        "source_index",
    ]
    lengths = {key: len(series[key]) for key in keys}
    assert len(set(lengths.values())) == 1, lengths


def test_series_starts_at_zero_elapsed_and_increases(client):
    flight_id = client.get("/api/flights").json()[0]["id"]
    series = client.get(f"/api/flights/{flight_id}/series").json()
    elapsed = series["elapsed_s"]
    assert elapsed[0] == 0
    assert all(b > a for a, b in zip(elapsed, elapsed[1:]))


def test_long_flights_are_decimated_to_the_requested_budget(client):
    """The 96-minute flight has 5,703 airborne fixes."""
    flights = client.get("/api/flights").json()
    longest = max(flights, key=lambda f: f["airtime_s"])
    series = client.get(
        f"/api/flights/{longest['id']}/series", params={"max_points": 500}
    ).json()
    assert series["n_fixes"] > 500
    assert len(series["elapsed_s"]) <= 500
    assert series["decimation"] > 1


def test_decimation_preserves_vario_extremes(client):
    """Averaging would flatten a brief strong climb into the surrounding
    glide, which is exactly the thing worth seeing on a barograph."""
    flights = client.get("/api/flights").json()
    longest = max(flights, key=lambda f: f["airtime_s"])

    full = client.get(
        f"/api/flights/{longest['id']}/series", params={"max_points": 100000}
    ).json()
    reduced = client.get(
        f"/api/flights/{longest['id']}/series", params={"max_points": 300}
    ).json()

    assert reduced["decimation"] > 1
    # The peak climb and peak sink should survive, not be smoothed away.
    assert max(reduced["vario_ms"]) == pytest.approx(max(full["vario_ms"]), abs=0.2)
    assert min(reduced["vario_ms"]) == pytest.approx(min(full["vario_ms"]), abs=0.2)


def test_series_indices_line_up_with_stored_segment_indices(client):
    """Segments carry start_idx/end_idx into the full airborne series; the
    UI needs source_index to place them on a decimated chart."""
    flights = client.get("/api/flights").json()
    flight = max(flights, key=lambda f: f["airtime_s"])
    detail = client.get(f"/api/flights/{flight['id']}").json()
    series = client.get(f"/api/flights/{flight['id']}/series").json()

    assert series["source_index"][0] == 0
    assert series["source_index"][-1] < series["n_fixes"]
    for turn in detail["analysis"]["segments"]["turns"]:
        assert 0 <= turn["start_idx"] < series["n_fixes"]
        assert turn["end_idx"] < series["n_fixes"]


def test_series_explains_itself_when_the_igc_file_has_moved(client, monkeypatch, tmp_path):
    """Charts need the original file. If it's gone, say so clearly instead
    of a bare 500 — the stored summary is still usable."""
    flight_id = client.get("/api/flights").json()[0]["id"]
    monkeypatch.setenv("FLIGHTDEBRIEF_IGC_DIR", str(tmp_path / "moved-away"))

    import sqlite3

    from flightdebrief import store

    conn = sqlite3.connect(store.db_path())
    conn.execute(
        "UPDATE flights SET source_path = ? WHERE id = ?",
        (str(tmp_path / "gone.igc"), flight_id),
    )
    conn.commit()
    conn.close()

    response = client.get(f"/api/flights/{flight_id}/series")
    assert response.status_code == 409
    assert "no longer where it was imported" in response.json()["detail"]


def test_series_of_an_unknown_flight_is_404(client):
    assert client.get("/api/flights/9999/series").status_code == 404


# --- heatmap ------------------------------------------------------------


def test_heatmap_pools_every_flight(client):
    payload = client.get("/api/heatmap").json()
    assert payload["n_flights"] == len(REAL_FLIGHTS)
    assert payload["n_samples"] > 1000
    assert payload["cells"]
    assert payload["bounds"] is not None


def test_heatmap_cells_carry_their_own_confidence(client):
    payload = client.get("/api/heatmap", params={"min_flights": 4}).json()
    assert all(c["n_flights"] >= 4 for c in payload["cells"])


def test_a_higher_bar_shows_fewer_squares(client):
    loose = client.get("/api/heatmap", params={"min_flights": 2}).json()
    strict = client.get("/api/heatmap", params={"min_flights": 8}).json()
    assert len(strict["cells"]) < len(loose["cells"])
    assert strict["n_cells_below_threshold"] > loose["n_cells_below_threshold"]


def test_cell_size_changes_the_resolution(client):
    fine = client.get("/api/heatmap", params={"cell_m": 100}).json()
    coarse = client.get("/api/heatmap", params={"cell_m": 300}).json()
    assert len(fine["cells"]) > len(coarse["cells"])


def test_heatmap_parameters_are_clamped(client):
    """A hand-typed URL shouldn't be able to ask for a million cells."""
    silly = client.get("/api/heatmap", params={"cell_m": 1, "min_flights": 0}).json()
    assert silly["cell_m"] >= 50
    assert silly["min_flights"] >= 1


def test_heatmap_is_cached_between_calls(client):
    """Pooling re-parses every IGC file, so a repeat call must not redo it."""
    import time

    client.get("/api/heatmap")  # warm
    start = time.perf_counter()
    client.get("/api/heatmap")
    assert time.perf_counter() - start < 1.0


def test_heatmap_bands_are_narrower_than_the_mixed_map(client):
    """Each band is a slice of the pooling, so it can only have less time
    in it than the map with heights mixed."""
    mixed = client.get("/api/heatmap").json()
    for band in ("low", "mid", "high"):
        payload = client.get("/api/heatmap", params={"band": band}).json()
        assert payload["band"] == band
        assert payload["total_hours"] < mixed["total_hours"]
        assert payload["cells"], f"the {band} band should still show squares"


def test_heatmap_cells_report_the_height_they_describe(client):
    payload = client.get("/api/heatmap", params={"band": "low"}).json()
    top = payload["low_band_top_m"]
    floor = payload["min_agl_m"]
    assert all(floor <= c["mean_agl_m"] <= top for c in payload["cells"])


def test_heatmap_band_thresholds_come_back_with_the_data(client):
    """So the UI labels its own controls from the backend instead of
    repeating the numbers and drifting out of step with the config."""
    payload = client.get("/api/heatmap").json()
    assert payload["min_agl_m"] > 0
    assert payload["low_band_top_m"] < payload["mid_band_top_m"]


def test_an_unknown_height_band_is_rejected_not_ignored(client):
    """Quietly serving the mixed map would look like a filter with no
    effect, which is how a typo becomes a wrong conclusion."""
    response = client.get("/api/heatmap", params={"band": "middling"})
    assert response.status_code == 422
    assert "middling" in response.json()["detail"]


def test_the_clearance_floor_drops_time_from_the_map(client):
    payload = client.get("/api/heatmap").json()
    assert payload["seconds_below_floor"] > 0


def test_heatmap_payload_is_finite_json(client):
    """NaN is not valid JSON and would break the frontend's parse."""
    text = client.get("/api/heatmap").text
    assert "NaN" not in text and "Infinity" not in text


def test_heatmap_on_an_empty_database(empty_client):
    payload = empty_client.get("/api/heatmap").json()
    assert payload["cells"] == []
    assert payload["n_flights"] == 0
    assert payload["warnings"]


# --- polar --------------------------------------------------------------


def test_polar_reports_every_flight_including_the_rejections(client):
    """The rejections are the evidence that the detector works, so the
    endpoint carries them rather than returning only the qualifying days."""
    payload = client.get("/api/polar").json()
    assert payload["n_flights"] == len(REAL_FLIGHTS)
    assert len(payload["flights"]) == len(REAL_FLIGHTS)
    assert 0 < payload["n_calm"] < payload["n_flights"]
    rejected = [f for f in payload["flights"] if not f["is_calm"]]
    assert rejected
    assert all(f["reasons"] for f in rejected)


def test_polar_point_carries_its_weight_and_uncertainty(client):
    payload = client.get("/api/polar").json()
    point = payload["best_point"]
    assert point is not None
    assert point["at_weight_kg"] == payload["at_weight_kg"]
    assert point["sink_ms"] < 0
    assert point["sink_stderr_ms"] > 0
    assert point["airspeed_kmh"] > 0
    # Wing area is not in any IGC header, so loading in kg/m2 is absent
    # rather than guessed.
    assert payload["wing_loading_kg_m2"] is None


def test_polar_states_the_airmass_error_it_measured(client):
    """The dominant uncertainty, and the one a single flight cannot give."""
    payload = client.get("/api/polar").json()
    assert payload["airmass_systematic_ms"] > 0
    assert payload["sink_range_ms"] is not None
    assert payload["warnings"]


def test_polar_payload_is_finite_json(client):
    text = client.get("/api/polar").text
    assert "NaN" not in text and "Infinity" not in text


def test_polar_is_cached_between_calls(client):
    """Pooling re-analyses every flight, so a repeat call must not redo it."""
    import time

    client.get("/api/polar")  # warm
    start = time.perf_counter()
    client.get("/api/polar")
    assert time.perf_counter() - start < 1.0


def test_polar_on_an_empty_database(empty_client):
    """With nothing to measure, the view needs something to say -- the text
    describing the flight that would produce a point, rather than an empty
    chart."""
    payload = empty_client.get("/api/polar").json()
    assert payload["n_flights"] == 0
    assert payload["points"] == []
    assert payload["best_point"] is None
    assert payload["required"]


# --- frontend shell -----------------------------------------------------


def test_index_is_never_cached(client):
    """index.html points at content-hashed bundles. If a browser caches the
    shell it keeps loading an old bundle, which is indistinguishable from a
    bug that was already fixed."""
    response = client.get("/")
    if response.status_code == 404:
        pytest.skip("frontend not built")
    assert response.status_code == 200
    assert "no-cache" in response.headers.get("cache-control", "")


# --- trends -------------------------------------------------------------


def test_trends_carry_definitions_and_data(client):
    payload = client.get("/api/trends").json()
    assert payload["metrics"]["conversion_rate"]["label"] == "Lift converted"
    assert len(payload["flights"]) == len(REAL_FLIGHTS)
    dates = [f["flight_date"] for f in payload["flights"]]
    assert dates == sorted(dates), "trends must be oldest first for charting"


def test_trends_on_an_empty_database_is_empty_not_an_error(empty_client):
    payload = empty_client.get("/api/trends").json()
    assert payload["flights"] == []
    assert payload["metrics"]


# --- ad-hoc analyze -----------------------------------------------------


def test_analyze_without_storing(client, sample_flight):
    payload = client.get("/api/analyze", params={"path": sample_flight.name}).json()
    assert payload["metrics"]["airtime_s"] > 0


def test_analyze_of_a_missing_file_is_404(client):
    assert client.get("/api/analyze", params={"path": "nope.igc"}).status_code == 404

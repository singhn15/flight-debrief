"""Height above ground, from an elevation model.

These tests run against a synthetic elevation tile rather than real SRTM
data: the network is never touched, and the right answer is known in closed
form, so a sign error or a transposed axis fails loudly instead of producing
plausible-looking nonsense.

The real-data counterpart to this file is the closure check in
tests/golden -- with the altitude offset fitted at launch only, height above
ground at landing is a free prediction, and across the flight logs it lands
within a few metres. That is what catches an error this file's synthetic
surface is too forgiving to notice.
"""
from __future__ import annotations

import gzip
import numpy as np
import pytest

from flightdebrief import terrain
from flightdebrief.config import Config
from flightdebrief.parser import FixSeries

# A tile coarser than the real 3601 side, which the code derives from the
# array rather than assuming -- a deliberate check that it does.
SIDE = 101
TILE = (28, 83)


def linear_tile(
    base: float = 1000.0, per_deg_east: float = 600.0, per_deg_south: float = 300.0
) -> np.ndarray:
    """A tile whose elevation is linear in latitude and longitude.

    Bilinear interpolation is exact on a linear surface, so any sampling
    error here is a real error and not interpolation slack.
    """
    rows = np.arange(SIDE) / (SIDE - 1)  # 0 at the north edge, 1 at the south
    cols = np.arange(SIDE) / (SIDE - 1)  # 0 at the west edge, 1 at the east
    return (
        base + per_deg_south * rows[:, None] + per_deg_east * cols[None, :]
    ).astype(np.float32)


def expected_elev(
    lat, lon, base=1000.0, per_deg_east=600.0, per_deg_south=300.0
) -> np.ndarray:
    south = (TILE[0] + 1) - np.asarray(lat)
    east = np.asarray(lon) - TILE[1]
    return base + per_deg_south * south + per_deg_east * east


def model(grid: np.ndarray | None = None) -> terrain.ElevationModel:
    return terrain.ElevationModel.from_grids({TILE: linear_tile() if grid is None else grid})


def flight(
    lat, lon, alt, t0: int = 0, gnss=None
) -> FixSeries:
    """A fix series with the given track. Altitude goes in both channels
    unless `gnss` overrides it."""
    n = len(lat)
    alt = np.asarray(alt, dtype=float)
    return FixSeries(
        t_s=np.arange(t0, t0 + n, dtype=np.int64),
        lat=np.asarray(lat, dtype=float),
        lon=np.asarray(lon, dtype=float),
        pressure_alt_m=alt,
        gnss_alt_m=alt.copy() if gnss is None else np.asarray(gnss, dtype=float),
        gsp_kmh=np.full(n, np.nan),
        hdt_deg=np.full(n, np.nan),
    )


# --- tile naming --------------------------------------------------------


@pytest.mark.parametrize(
    "lat,lon,expected",
    [
        (28, 83, "N28E083"),
        (0, 0, "N00E000"),
        (-34, 18, "S34E018"),
        (47, -123, "N47W123"),
        (-9, -78, "S09W078"),
    ],
)
def test_tile_names_cover_every_quadrant(lat, lon, expected):
    assert terrain.tile_name(lat, lon) == expected


# --- sampling geometry --------------------------------------------------


def test_sampling_is_exact_on_a_linear_surface():
    m = model()
    lat = np.array([28.1, 28.5, 28.9])
    lon = np.array([83.2, 83.5, 83.75])
    got = m.sample(lat, lon)
    np.testing.assert_allclose(got, expected_elev(lat, lon), atol=1e-3)


def test_row_zero_is_the_northern_edge():
    """The single easiest thing to get backwards, and a flip would put the
    glider underground on one side of the hill and in orbit on the other.

    The tile rises southward, so a point near the south edge must read
    higher than one near the north edge.
    """
    m = model()
    north, south = m.sample(np.array([28.95]), np.array([83.5]))[0], m.sample(
        np.array([28.05]), np.array([83.5])
    )[0]
    assert south > north
    # And by the right amount: 0.9 degrees of it, at 300 m per degree.
    assert south - north == pytest.approx(0.9 * 300.0, abs=1.0)


def test_longitude_increases_eastward():
    m = model()
    west = m.sample(np.array([28.5]), np.array([83.05]))[0]
    east = m.sample(np.array([28.5]), np.array([83.95]))[0]
    assert east - west == pytest.approx(0.9 * 600.0, abs=1.0)


def test_a_point_on_the_far_tile_edge_does_not_overrun():
    """lon == 84.0 lands on the shared edge column; the index must clamp
    instead of reading past the end of the array."""
    m = model()
    value = m.sample(np.array([28.0]), np.array([83.999999]))[0]
    assert np.isfinite(value)
    assert value == pytest.approx(expected_elev(28.0, 83.999999), abs=1.0)


def test_voids_become_nan_rather_than_a_sentinel_elevation():
    grid = linear_tile()
    grid[40:60, 40:60] = np.nan  # as _decode marks SRTM's -32768
    got = model(grid).sample(np.array([28.5]), np.array([83.5]))
    assert np.isnan(got[0]), "a void must not read as an elevation"


def test_positions_outside_any_cached_tile_are_nan_not_zero():
    """A zero here would read as sea level and silently become a 1600 m
    error at a Himalayan launch."""
    got = model().sample(np.array([28.5, 45.0]), np.array([83.5, 7.0]))
    assert np.isfinite(got[0])
    assert np.isnan(got[1])


def test_decoding_rejects_a_non_square_tile():
    m = terrain.ElevationModel(allow_fetch=False)
    with pytest.raises(ValueError, match="not square"):
        m._decode(gzip.compress(np.arange(10, dtype=">i2").tobytes()))


def test_decoding_maps_the_void_sentinel_to_nan():
    m = terrain.ElevationModel(allow_fetch=False)
    raw = np.array([[100, terrain.VOID], [200, 300]], dtype=">i2")
    grid = m._decode(gzip.compress(raw.tobytes()))
    assert np.isnan(grid[0, 1])
    assert grid[0, 0] == 100 and grid[1, 1] == 300


# --- calibration --------------------------------------------------------


def level_flight_over_known_ground(datum_error: float = 0.0, n: int = 120):
    """A flight that starts and ends on the ground, climbing in between.

    Ground elevation is known exactly from the linear tile, so the correct
    AGL is known exactly too. `datum_error` shifts the recorded altitude the
    way an uncalibrated pressure sensor or an ellipsoid-vs-geoid difference
    would, and the calibration is supposed to remove it entirely.
    """
    lat = np.full(n, 28.5)
    lon = np.linspace(83.4, 83.6, n)
    ground = expected_elev(lat, lon)
    # On the ground for the first and last 15 fixes, 200 m up in the middle.
    agl = np.zeros(n)
    agl[15:-15] = 200.0
    return flight(lat, lon, ground + agl + datum_error), ground, agl


@pytest.mark.parametrize("datum_error", [0.0, +95.0, -48.0])
def test_calibration_removes_an_arbitrary_datum_offset(datum_error):
    fixes, ground, true_agl = level_flight_over_known_ground(datum_error)
    prof = terrain.profile(fixes, model())

    assert prof.source == terrain.SRTM
    assert prof.offset_m == pytest.approx(-datum_error, abs=1e-6)
    np.testing.assert_allclose(prof.ground_elev_m, ground, atol=1e-3)
    np.testing.assert_allclose(prof.agl_m, true_agl, atol=1e-3)


def test_closure_error_is_near_zero_when_the_offset_is_the_only_error():
    fixes, _, _ = level_flight_over_known_ground(datum_error=70.0)
    prof = terrain.profile(fixes, model())
    assert prof.closure_error_m == pytest.approx(0.0, abs=1e-6)


def test_closure_error_reports_a_scale_error_it_cannot_correct():
    """The residual a single offset cannot absorb.

    Pressure altitude compresses or stretches with the day's temperature, so
    a flight that lands well below launch accumulates error with the height
    lost. Calibrating at launch leaves exactly that behind, which is the
    point of reporting it rather than fitting it away.
    """
    n = 120
    lat = np.full(n, 28.5)
    # Sits on launch for the first 15 fixes, then flies west so the ground
    # falls away. Without the hold there is no ground time to calibrate
    # against and the offset absorbs part of the descent.
    lon = np.concatenate([np.full(15, 83.9), np.linspace(83.9, 83.1, n - 15)])
    ground = expected_elev(lat, lon)
    drop = ground[0] - ground[-1]
    # A sensor reading 12% short on the height lost, as warm air makes a
    # barometer do. Launch is still exactly right -- that is the problem,
    # and it is why no single offset can remove this.
    recorded = ground[0] - (ground[0] - ground) * 0.88
    fixes = flight(lat, lon, recorded)
    prof = terrain.profile(fixes, model())

    assert prof.offset_m == pytest.approx(0.0, abs=1e-6)
    assert prof.closure_error_m == pytest.approx(0.12 * drop, rel=0.05)
    # Large enough to earn a warning rather than passing silently.
    assert any("closes" in w for w in prof.warnings)


def test_a_log_that_starts_in_the_air_is_flagged_not_silently_trusted():
    fixes, _, _ = level_flight_over_known_ground()
    prof = terrain.profile(fixes, model(), had_ground_time=False)
    assert any("start in the air" in w for w in prof.warnings)


def test_no_coverage_yields_no_agl_and_says_so():
    fixes, _, _ = level_flight_over_known_ground()
    far = flight(fixes.lat + 20.0, fixes.lon + 20.0, fixes.pressure_alt_m)
    prof = terrain.profile(far, model())

    assert prof.source == terrain.NONE
    assert prof.coverage == 0.0
    assert np.isnan(prof.agl_m).all()
    assert any("No elevation data covers this flight" in w for w in prof.warnings)


def test_an_offline_model_with_a_cold_cache_warns_instead_of_fetching(tmp_path):
    m = terrain.ElevationModel(allow_fetch=False, cache=tmp_path)
    got = m.sample(np.array([28.5]), np.array([83.5]))
    assert np.isnan(got[0])
    assert any("fetching is disabled" in w for w in m.warnings)


def test_a_corrupt_cached_tile_is_discarded(tmp_path):
    bad = tmp_path / "N28E083.hgt.gz"
    bad.write_bytes(b"this is not gzip")
    m = terrain.ElevationModel(allow_fetch=False, cache=tmp_path)
    assert np.isnan(m.sample(np.array([28.5]), np.array([83.5]))[0])
    assert any("corrupt" in w for w in m.warnings)
    assert not bad.exists(), "a poisoned tile must not survive to be re-read"


# --- the altitude channel ----------------------------------------------


def test_gnss_is_preferred_for_absolute_height():
    fixes, _, _ = level_flight_over_known_ground()
    _, channel = terrain.choose_altitude(fixes)
    assert channel == "gnss"


def test_pressure_is_used_when_gnss_altitude_is_absent_or_flat():
    fixes, _, _ = level_flight_over_known_ground()
    no_gnss = flight(
        fixes.lat, fixes.lon, fixes.pressure_alt_m,
        gnss=np.full(len(fixes), np.nan),
    )
    assert terrain.choose_altitude(no_gnss)[1] == "pressure"

    flat = flight(
        fixes.lat, fixes.lon, fixes.pressure_alt_m,
        gnss=np.zeros(len(fixes)),
    )
    assert terrain.choose_altitude(flat)[1] == "pressure"


# --- the summary --------------------------------------------------------


def test_min_agl_ignores_both_ends_of_the_flight():
    """Launch is zero by construction and landing is zero by physics. A
    minimum that included either would be the same number every flight.

    Calibration uses the whole file and the summary uses the airborne slice,
    which is how analyze() wires the two together.
    """
    n = 400
    fixes, _, _ = level_flight_over_known_ground(n=n)
    prof = terrain.profile(fixes, model())
    air, air_prof = fixes.slice(15, n - 16), prof.slice(15, n - 16)
    summary = terrain.summarise(air_prof, air, Config())

    assert summary.min_agl_m == pytest.approx(200.0, abs=1.0)
    assert summary.max_agl_m == pytest.approx(200.0, abs=1.0)


def test_min_agl_rejects_a_single_bad_elevation_cell():
    """A 30 m grid occasionally puts one cell tens of metres off -- a gorge
    averaged against its walls, a cliff edge between two posts. A strict
    minimum would report that artefact as the closest approach to the ground.

    The grid here is fine enough that the glider crosses one cell in a few
    seconds, as it does over real 30 m data. That matters: at a coarse grid
    spacing a single cell takes half a minute to cross and is no longer a
    spike that any filter should reject.
    """
    side, n = 401, 600
    flat = np.full((side, side), 1000.0, dtype=np.float32)
    lat = np.full(n, 28.5)
    lon = np.linspace(83.01, 83.99, n)  # ~2 fixes per cell
    # On the ground at each end, 200 m up in between, so the offset is zero.
    agl = np.zeros(n)
    agl[15:-15] = 200.0
    fixes = flight(lat, lon, 1000.0 + agl)
    air = slice(15, n - 16)

    def reported(grid: np.ndarray) -> float:
        prof = terrain.profile(
            fixes, terrain.ElevationModel.from_grids({TILE: grid})
        )
        return terrain.summarise(
            prof.slice(air.start, air.stop), fixes.slice(air.start, air.stop),
            Config(),
        ).min_agl_m, prof

    clean, _ = reported(flat)
    spiked = flat.copy()
    spiked[200, 200] = 1180.0  # one cell 180 m too high
    got, prof = reported(spiked)

    assert np.nanmin(prof.agl_m) < 120.0, "the spike must reach the raw series"
    assert clean == pytest.approx(200.0, abs=1.0)
    assert got == pytest.approx(clean, abs=5.0), (
        "but it must not survive into the reported minimum"
    )


def test_summary_is_all_nan_when_there_is_no_terrain():
    fixes, _, _ = level_flight_over_known_ground()
    far = flight(fixes.lat + 20.0, fixes.lon + 20.0, fixes.pressure_alt_m)
    prof = terrain.profile(far, model())
    summary = terrain.summarise(prof, far, Config())

    assert summary.source == terrain.NONE
    assert np.isnan(summary.max_agl_m)
    assert np.isnan(summary.min_agl_m)


def test_launch_and_landing_elevations_come_from_the_right_ends():
    n = 120
    lat = np.full(n, 28.5)
    lon = np.linspace(83.1, 83.9, n)  # flies east, so the ground rises
    ground = expected_elev(lat, lon)
    fixes = flight(lat, lon, ground)
    prof = terrain.profile(fixes, model())
    summary = terrain.summarise(prof, fixes, Config())

    assert summary.launch_elev_m == pytest.approx(ground[0], abs=1.0)
    assert summary.landing_elev_m == pytest.approx(ground[-1], abs=1.0)
    assert summary.landing_elev_m > summary.launch_elev_m


def test_empty_flight_does_not_raise():
    empty = flight([], [], [])
    prof = terrain.profile(empty, model())
    assert len(prof.agl_m) == 0
    assert terrain.summarise(prof, empty, Config()).source == terrain.NONE

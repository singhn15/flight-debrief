"""Pooling lift across flights onto a grid.

The grid maths is tested on constructed samples where the answer is known.
The thing most worth pinning is the confidence rule: a cell is only shown
when several separate flights visited it, because one flight's thermal is
one day's weather however many samples it contributed.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from flightdebrief import heatmap, store
from flightdebrief.config import Config
from flightdebrief.geo import haversine

LAT0, LON0 = 28.26, 83.93
M_PER_DEG_LAT = 110574.0


def samples(spec: list[tuple[float, float, float, int]], dt: float = 1.0):
    """Build arrays from (north_metres, east_metres, lift, flight) tuples."""
    m_per_deg_lon = 111320.0 * np.cos(np.radians(LAT0))
    lat = np.array([LAT0 + n / M_PER_DEG_LAT for n, _, _, _ in spec])
    lon = np.array([LON0 + e / m_per_deg_lon for _, e, _, _ in spec])
    lift = np.array([v for _, _, v, _ in spec], dtype=float)
    flight = np.array([f for _, _, _, f in spec], dtype=np.int32)
    # A flat 300 m above the ground unless a test says otherwise: high
    # enough to clear the clearance floor so the grid maths is tested on
    # its own, without the height filter quietly removing samples.
    agl = np.full(len(spec), 300.0)
    return (
        lat,
        lon,
        lift,
        np.full(len(spec), dt),
        np.full(len(spec), 1500.0),
        agl,
        flight,
    )


def grid(spec, cell_m=150.0, min_flights=3, dt=1.0):
    return heatmap.build_grid(*samples(spec, dt), cell_m, min_flights)


# --- the confidence rule ------------------------------------------------


def test_a_cell_needs_several_flights_to_appear():
    """Twenty samples from one flight is one thermal on one day."""
    one_flight = [(10.0, 10.0, 2.0, 0)] * 20
    cells, below = grid(one_flight, min_flights=3)
    assert cells == []
    assert below == 1


def test_a_cell_visited_by_enough_flights_appears():
    three_flights = [(10.0, 10.0, 2.0, f) for f in (0, 1, 2)]
    cells, below = grid(three_flights, min_flights=3)
    assert len(cells) == 1
    assert cells[0].n_flights == 3
    assert below == 0


def test_the_threshold_is_flights_not_samples():
    """Many samples from two flights still fails a three-flight bar."""
    cells, _ = grid([(10.0, 10.0, 2.0, f) for f in (0, 1)] * 50, min_flights=3)
    assert cells == []


def test_raising_the_bar_drops_the_thinner_cells():
    spec = (
        [(10.0, 10.0, 2.0, f) for f in range(3)]  # 3 flights
        + [(10.0, 400.0, 1.0, f) for f in range(6)]  # 6 flights, further east
    )
    assert len(grid(spec, min_flights=3)[0]) == 2
    assert len(grid(spec, min_flights=5)[0]) == 1


# --- binning ------------------------------------------------------------


def test_samples_within_one_cell_are_pooled():
    # Three points 40 m apart all land in the same 150 m cell.
    cells, _ = grid([(0.0, 0.0, 1.0, 0), (40.0, 40.0, 2.0, 1), (80.0, 80.0, 3.0, 2)])
    assert len(cells) == 1
    assert cells[0].mean_lift_ms == pytest.approx(2.0)


def test_samples_in_different_cells_are_separated():
    cells, _ = grid(
        [(0.0, 0.0, 1.0, f) for f in range(3)]
        + [(0.0, 500.0, 3.0, f) for f in range(3)]
    )
    assert len(cells) == 2
    # Sorted strongest first.
    assert cells[0].mean_lift_ms > cells[1].mean_lift_ms


def test_cell_size_controls_the_resolution():
    spec = [(0.0, 0.0, 1.0, f) for f in range(3)] + [
        (0.0, 200.0, 3.0, f) for f in range(3)
    ]
    # 200 m apart: separate at 150 m resolution, together at 500 m.
    assert len(grid(spec, cell_m=150.0)[0]) == 2
    assert len(grid(spec, cell_m=500.0)[0]) == 1


def test_cell_bounds_enclose_their_centre():
    cells, _ = grid([(10.0, 10.0, 1.0, f) for f in range(3)])
    cell = cells[0]
    assert cell.lat_min < cell.lat < cell.lat_max
    assert cell.lon_min < cell.lon < cell.lon_max


def test_cell_bounds_are_about_one_cell_wide():
    cells, _ = grid([(10.0, 10.0, 1.0, f) for f in range(3)], cell_m=150.0)
    cell = cells[0]
    height_m = (cell.lat_max - cell.lat_min) * M_PER_DEG_LAT
    assert height_m == pytest.approx(150.0, rel=0.01)


# --- weighting ----------------------------------------------------------


def test_time_is_what_weights_a_cell_not_sample_count():
    """Fix intervals vary, so a sparse stretch must not count the same as
    a dense one of equal duration."""
    lat, lon, lift, dt, alt, agl, flight = samples(
        [(0.0, 0.0, 4.0, 0), (10.0, 10.0, 0.0, 1), (20.0, 20.0, 0.0, 2)]
    )
    # The first sample represents 10 s, the others 1 s each.
    dt = np.array([10.0, 1.0, 1.0])
    cells, _ = heatmap.build_grid(lat, lon, lift, dt, alt, agl, flight, 150.0, 3)
    # Unweighted this would be 1.33; weighted by time it is 3.33.
    assert cells[0].mean_lift_ms == pytest.approx(40 / 12)


def test_a_cell_of_zero_duration_still_reports_a_mean():
    lat, lon, lift, dt, alt, agl, flight = samples(
        [(0.0, 0.0, 1.0, 0), (5.0, 5.0, 3.0, 1), (9.0, 9.0, 2.0, 2)]
    )
    cells, _ = heatmap.build_grid(
        lat, lon, lift, np.zeros(3), alt, agl, flight, 150.0, 3
    )
    assert cells[0].mean_lift_ms == pytest.approx(2.0)
    assert cells[0].seconds == 0


def test_seconds_accumulate_across_flights():
    cells, _ = grid([(10.0, 10.0, 1.0, f) for f in range(4)], dt=5.0)
    assert cells[0].seconds == pytest.approx(20.0)


def test_best_lift_is_an_upper_percentile_not_the_maximum():
    """One noisy spike shouldn't become the cell's headline."""
    spec = [(10.0, 10.0, 0.0, f) for f in range(10)]
    spec.append((10.0, 10.0, 50.0, 10))
    cells, _ = grid(spec, min_flights=3)
    assert cells[0].best_lift_ms < 50.0


# --- edges --------------------------------------------------------------


def test_no_samples_is_an_empty_grid():
    empty = np.array([])
    cells, below = heatmap.build_grid(
        empty, empty, empty, empty, empty, empty, empty, 150.0, 3
    )
    assert cells == []
    assert below == 0


def test_negative_cells_are_kept_and_sort_last():
    spec = [(0.0, 0.0, 1.0, f) for f in range(3)] + [
        (0.0, 500.0, -1.5, f) for f in range(3)
    ]
    cells, _ = grid(spec)
    assert len(cells) == 2
    assert cells[-1].mean_lift_ms == pytest.approx(-1.5)


# --- height bands -------------------------------------------------------
#
# The point of the bands is that a square is not one place: a trigger
# worked at 80 m over a spur and a thermal crossed 400 m higher share
# coordinates and give opposite advice. These check the split is clean --
# nothing in two bands, nothing lost between them -- and that the floor
# removes the near-ground samples without removing flights that have no
# elevation data at all.


def test_the_bands_partition_everything_above_the_floor():
    """Each sample lands in exactly one of low/mid/high, or in neither
    because it is too low or has no elevation under it. A gap or an overlap
    would double-count time or lose it silently."""
    config = Config()
    agl = np.array([-20.0, 0.0, 29.9, 30.0, 99.9, 100.0, 199.9, 200.0, 800.0, np.nan])
    counts = sum(
        heatmap.band_mask(agl, band, config).astype(int)
        for band in ("low", "mid", "high")
    )
    expected = np.array([0, 0, 0, 1, 1, 1, 1, 1, 1, 0])
    assert list(counts) == list(expected)


def test_the_bands_split_at_the_configured_heights():
    config = Config()
    agl = np.array([50.0, 150.0, 400.0])
    assert list(heatmap.band_mask(agl, "low", config)) == [True, False, False]
    assert list(heatmap.band_mask(agl, "mid", config)) == [False, True, False]
    assert list(heatmap.band_mask(agl, "high", config)) == [False, False, True]


def test_the_floor_is_a_config_field_not_a_constant():
    agl = np.array([10.0, 50.0])
    loose = Config(lift_map_min_agl_m=5.0)
    assert list(heatmap.band_mask(agl, "all", loose)) == [True, True]
    assert list(heatmap.band_mask(agl, "low", loose)) == [True, True]


def test_samples_scraping_the_ground_are_in_no_band_at_all():
    """Including 'all'. The flare at landing and the ground run off the
    takeoff lip are not air a pilot could have used."""
    config = Config()
    agl = np.array([-30.0, 5.0, 29.0])
    for band in heatmap.HEIGHT_BANDS:
        assert not heatmap.band_mask(agl, band, config).any(), band


def test_fixes_without_elevation_data_survive_rather_than_vanish():
    """A cold tile cache must not silently delete a flight from the map."""
    config = Config()
    agl = np.array([np.nan, np.nan, 120.0])
    assert list(heatmap.band_mask(agl, "all", config)) == [True, True, True]
    assert list(heatmap.band_mask(agl, "unknown", config)) == [True, True, False]
    # ...but they cannot be sorted by a height nobody knows.
    for band in ("low", "mid", "high"):
        assert not heatmap.band_mask(agl, band, config)[:2].any(), band


def test_an_unknown_band_name_is_an_error():
    """Silently serving 'all' instead would look like a filter with no
    effect, which is how a typo becomes a wrong conclusion."""
    with pytest.raises(ValueError, match="unknown height band"):
        heatmap.band_mask(np.array([100.0]), "middling", Config())


def test_one_square_at_two_heights_is_two_cells():
    """The whole point. Same coordinates, 60 m and 400 m above the ground,
    opposite air -- and a single cell would report their average."""
    config = Config()
    spec = [(10.0, 10.0, -0.5, f) for f in range(3)] + [
        (10.0, 10.0, 2.0, f) for f in range(3)
    ]
    lat, lon, lift, dt, alt, _, flight = samples(spec)
    agl = np.array([60.0] * 3 + [400.0] * 3)
    frame = heatmap.GridFrame.over(lat, lon)

    def band(name):
        keep = heatmap.band_mask(agl, name, config)
        cells, _ = heatmap.build_grid(
            lat[keep], lon[keep], lift[keep], dt[keep], alt[keep], agl[keep],
            flight[keep], 150.0, 3, frame=frame,
        )
        return cells

    low, high, mixed = band("low"), band("high"), band("all")
    assert len(low) == len(high) == len(mixed) == 1
    assert low[0].mean_lift_ms == pytest.approx(-0.5)
    assert high[0].mean_lift_ms == pytest.approx(2.0)
    # Averaging the two is exactly the answer that helps nobody.
    assert mixed[0].mean_lift_ms == pytest.approx(0.75)
    # Same square: the bands must not shift the lattice under themselves.
    assert low[0].lat_min == pytest.approx(high[0].lat_min)
    assert low[0].lon_min == pytest.approx(high[0].lon_min)


def test_the_grid_frame_comes_from_the_whole_set_not_the_subset():
    """Deriving the origin from the samples being binned slides the whole
    lattice when a band moves the south-westmost sample, so the same square
    at two heights stops being the same square. That failure looked like a
    perfectly clean split: every cell in exactly one band."""
    spec = [(0.0, 0.0, 1.0, f) for f in range(3)] + [
        (120.0, 0.0, 1.0, f) for f in range(3)
    ]
    lat, lon, lift, dt, alt, agl, flight = samples(spec)
    frame = heatmap.GridFrame.over(lat, lon)
    # Bin only the northern half, which no longer contains the corner the
    # unframed call would anchor on.
    north = np.arange(len(lat)) >= 3
    framed, _ = heatmap.build_grid(
        lat[north], lon[north], lift[north], dt[north], alt[north], agl[north],
        flight[north], 150.0, 3, frame=frame,
    )
    unframed, _ = heatmap.build_grid(
        lat[north], lon[north], lift[north], dt[north], alt[north], agl[north],
        flight[north], 150.0, 3,
    )
    whole, _ = heatmap.build_grid(*samples(spec), 150.0, 3, frame=frame)
    assert framed[0].lat_min == pytest.approx(whole[0].lat_min)
    assert unframed[0].lat_min != pytest.approx(whole[0].lat_min)


def test_a_cell_reports_the_height_it_describes():
    lat, lon, lift, dt, alt, _, flight = samples(
        [(10.0, 10.0, 1.0, f) for f in range(3)]
    )
    agl = np.array([100.0, 200.0, 300.0])
    cells, _ = heatmap.build_grid(
        lat, lon, lift, dt, alt, agl, flight, 150.0, 3
    )
    assert cells[0].mean_agl_m == pytest.approx(200.0)


def test_a_cell_with_no_elevation_data_reports_no_height():
    """None, never zero -- zero would read as ground level."""
    lat, lon, lift, dt, alt, _, flight = samples(
        [(10.0, 10.0, 1.0, f) for f in range(3)]
    )
    cells, _ = heatmap.build_grid(
        lat, lon, lift, dt, alt, np.full(3, np.nan), flight, 150.0, 3
    )
    assert cells[0].mean_agl_m is None


# --- against the real logbook -------------------------------------------


@pytest.fixture(scope="module")
def real_logbook(tmp_path_factory):
    """Every real flight pooled once. Re-binning is milliseconds, so every
    test below works off this rather than re-reading 28 IGC files."""
    from ..conftest import RAW_IGC

    path = tmp_path_factory.mktemp("heat") / "heat.db"
    conn = store.connect(path)
    results, _ = store.import_directory(RAW_IGC, conn)
    if len(results) < 3:
        pytest.skip("needs several real flights")
    return conn, heatmap.collect_samples(conn, Config())


@pytest.fixture(scope="module")
def real_heatmap(real_logbook):
    conn, pooled = real_logbook
    return heatmap.compute_heatmap(conn, Config(), samples=pooled)


@pytest.fixture(scope="module")
def real_bands(real_logbook):
    conn, pooled = real_logbook
    return {
        band: heatmap.compute_heatmap(conn, Config(), samples=pooled, band=band)
        for band in heatmap.HEIGHT_BANDS
    }


def test_real_flights_produce_a_usable_map(real_heatmap):
    assert real_heatmap.n_flights >= 3
    assert real_heatmap.n_samples > 1000
    assert real_heatmap.cells, "expected some cells to clear the flight bar"
    assert real_heatmap.bounds is not None


def test_the_colour_midpoint_is_the_site_median_not_zero(real_heatmap):
    """A pilot spends disproportionate time circling in rising air, so the
    pooled median is positive. Centring a diverging scale on zero would
    paint almost the whole site as lift."""
    assert real_heatmap.median_lift_ms > 0


def test_every_shown_cell_clears_the_flight_threshold(real_heatmap):
    assert all(c.n_flights >= real_heatmap.min_flights for c in real_heatmap.cells)


def test_ranking_at_a_higher_bar_is_a_subset(real_heatmap):
    loose = real_heatmap.ranked(3)
    strict = real_heatmap.ranked(8)
    assert len(strict) < len(loose)
    assert all(c in loose for c in strict)
    # Still strongest-first.
    assert strict == sorted(strict, key=lambda c: -c.mean_lift_ms)


def test_climb_starts_are_collected(real_heatmap):
    assert real_heatmap.climb_starts
    assert all(c.gain_m > 0 for c in real_heatmap.climb_starts)


def test_lift_values_are_physically_plausible(real_heatmap):
    for cell in real_heatmap.cells:
        assert -5 < cell.mean_lift_ms < 5, "implausible mean air-relative lift"
        assert cell.seconds >= 0


def test_an_empty_database_maps_nothing(tmp_path):
    conn = store.connect(tmp_path / "empty.db")
    result = heatmap.compute_heatmap(conn, Config())
    assert result.cells == []
    assert result.n_flights == 0
    assert result.bounds is None
    assert result.warnings


def test_an_empty_band_is_distinguishable_from_an_empty_logbook(tmp_path):
    """Different words are owed: "you have never flown at that height" is
    not "import some flights"."""
    conn = store.connect(tmp_path / "empty.db")
    result = heatmap.compute_heatmap(conn, Config(), band="high")
    assert result.site_n_flights == 0
    assert result.band == "high"


# --- height bands against the real logbook ------------------------------


def test_every_band_is_populated_enough_to_be_worth_showing(real_bands):
    """A band that yields no squares is a filter that hides the map rather
    than splitting it. This is the check that rejected equal-width bands:
    at a 150 m band width the 300-450 m band yields one square and the
    450 m+ band none."""
    for band in ("low", "mid", "high"):
        assert len(real_bands[band].cells) >= 20, f"{band} band is too thin"


def test_the_air_gets_better_with_height_above_the_ground(real_bands):
    """Not an assumption -- the reason the bands exist. On this logbook the
    median air-relative lift climbs monotonically with height above ground,
    so a square that mixes heights averages a real gradient away. An
    inverted AGL sign anywhere upstream reverses this."""
    low = real_bands["low"].median_lift_ms
    mid = real_bands["mid"].median_lift_ms
    high = real_bands["high"].median_lift_ms
    assert low < mid < high


def test_the_bands_account_for_all_the_pooled_time(real_bands, real_logbook):
    """Nothing falls between the bands, and nothing is counted twice: the
    three heights plus the no-elevation-data set add up to the mixed map,
    and that plus what the floor removed is the whole pooling."""
    _, pooled = real_logbook
    mixed = real_bands["all"]
    banded = sum(real_bands[b].total_hours for b in ("low", "mid", "high", "unknown"))
    assert banded == pytest.approx(mixed.total_hours, rel=1e-9)
    whole = float(pooled.dt.sum()) / 3600.0
    assert mixed.total_hours + mixed.seconds_below_floor / 3600.0 == pytest.approx(
        whole, rel=1e-9
    )
    # And the floor really does take something out, or it is decoration.
    assert mixed.seconds_below_floor > 60.0


def test_squares_really_do_split_across_bands(real_bands):
    """If no square appeared in more than one band the feature would be
    doing nothing -- and that is exactly what a grid misaligned between
    bands looks like."""
    def keys(band):
        return {
            (round(c.lat, 5), round(c.lon, 5)) for c in real_bands[band].cells
        }

    low, mid, high = keys("low"), keys("mid"), keys("high")
    shared = (low & mid) | (mid & high) | (low & high)
    assert len(shared) > 20


def test_a_square_keeps_its_bounds_across_bands(real_bands):
    """Same lattice in every band, or "the same square at two heights" is
    not the same square."""
    index = {}
    for band in ("all", "low", "mid", "high"):
        for cell in real_bands[band].cells:
            key = (round(cell.lat, 5), round(cell.lon, 5))
            previous = index.setdefault(key, cell)
            assert cell.lat_min == pytest.approx(previous.lat_min)
            assert cell.lon_min == pytest.approx(previous.lon_min)


def test_a_bands_flight_count_describes_that_band(real_bands):
    """Not the logbook. Four of these 28 flights never got 200 m above the
    ground, so the high band is pooled from fewer flights than the site."""
    assert real_bands["high"].n_flights < real_bands["high"].site_n_flights
    assert real_bands["high"].site_n_flights == real_bands["all"].site_n_flights


def test_every_banded_cell_reports_a_height_inside_its_band(real_bands):
    config = Config()
    bounds = {
        "low": (config.lift_map_min_agl_m, config.lift_map_low_band_top_m),
        "mid": (config.lift_map_low_band_top_m, config.lift_map_mid_band_top_m),
        "high": (config.lift_map_mid_band_top_m, 10_000.0),
    }
    for band, (floor, ceiling) in bounds.items():
        for cell in real_bands[band].cells:
            assert cell.mean_agl_m is not None
            assert floor <= cell.mean_agl_m <= ceiling, (band, cell.mean_agl_m)


# --- the clearance floor against the real logbook -----------------------


# The two places this pilot lands. Pinned by coordinates because "where the
# flights landed" is not a thing that can be computed by averaging: the
# landings fall in two fields about 2 km apart, and an earlier version of
# this test took the median of every flight's last fix. That point is not in
# either field. With 28 flights it happened to fall near the lakeside one and
# the test passed; once five more flights (all landing in the west field)
# were added it fell between them and failed, although nothing about the
# feature had changed. A median of scattered points is a fact about the
# sample, not about the site.
LAKESIDE_LANDING = (28.22689, 83.93408)
WEST_LANDING = (28.23405, 83.90567)


def _cell_at(result, lat_lon, within_m=130.0):
    """The map square at a known place, or a failure if there is none.

    Not simply the nearest square: when a square drops off the map (below the
    confidence bar after the floor is applied) the nearest one is a
    *neighbour*, and quietly reporting the neighbour's lift as the answer is
    how a test ends up checking the wrong place and passing.

    `within_m` is the distance from a cell's CENTRE (c.lat/c.lon) to the pinned
    point, so it has to clear two scales at a 150 m cell size. A point sitting
    in its own correct cell can be up to sqrt(75^2 + 75^2) ~= 106 m from that
    centre (the corner), so 100 was too tight: the pool's grid origin is
    min(lat)/min(lon) of every flight, so each added flight shifts the lattice
    under these fixed landing coords and drifts the point toward a corner --
    exactly the logbook-growth fragility this test was meant to kill. A genuine
    neighbour is an *adjacent* cell, one 150 m pitch away. 130 sits clear of
    both: above the 106 m own-cell corner, below the 150 m neighbour. Do not
    lower it back to 100.
    """
    cell = min(
        result.cells, key=lambda c: haversine(c.lat, c.lon, *lat_lon)
    )
    gap = float(haversine(cell.lat, cell.lon, *lat_lon))
    assert gap < within_m, (
        f"no square within {within_m:.0f} m of {lat_lon}; the nearest is "
        f"{gap:.0f} m away, so this would be reporting a neighbour"
    )
    return cell


def _before_and_after_the_floor(real_logbook):
    conn, pooled = real_logbook
    no_floor = replace(Config(), lift_map_min_agl_m=-10_000.0)
    before = heatmap.compute_heatmap(conn, no_floor, samples=pooled)
    after = heatmap.compute_heatmap(conn, Config(), samples=pooled)
    return before, after


def test_the_floor_removes_the_ground_run_and_the_flare(real_logbook):
    """The lakeside landing field was reading as the best lift on the map.
    It was the flare: every flight's last seconds sit in that square with
    the vario swinging positive as the wing is braked. With the floor
    applied the same square reads as sink, which is what a pilot arriving
    there actually finds.

    This is the check that was worth writing -- the direction of the
    change was not predictable from the code, and a square flipping from
    +0.56 to -0.70 is not a rounding difference. Measured on 10 flights,
    and unchanged when the logbook grew from 28 flights to 33 (none of the
    new ones landed here).
    """
    before, after = _before_and_after_the_floor(real_logbook)
    b, a = _cell_at(before, LAKESIDE_LANDING), _cell_at(after, LAKESIDE_LANDING)

    assert b.mean_lift_ms > 0.2, (
        f"expected the flare to read as lift, got {b.mean_lift_ms:+.2f} m/s "
        f"(measured +0.56 on 10 flights)"
    )
    assert a.mean_lift_ms < -0.2, (
        f"the floor should expose the sink, got {a.mean_lift_ms:+.2f} m/s "
        f"(measured -0.70)"
    )
    assert before.seconds_below_floor == 0 and after.seconds_below_floor > 0


def test_the_floor_does_not_flip_the_west_landing_field(real_logbook):
    """The flare effect is specific to a field, not a property of landing.

    The west field -- where the most flights end, including every one added
    in December -- reads slightly negative without the floor (-0.06) and
    slightly positive with it (+0.20), the opposite of the lakeside field.
    The honest reading is that this field's approach is not flown the way
    the lakeside one is, so no flare spike sits in its square.

    Recorded as bounds rather than a direction so that it describes what is
    known without claiming to understand it: this field neither reads as
    lift before the floor nor turns to sink after it. If a future logbook
    makes this fail, that is information about the site, and the right
    response is to look at the new flights, not to widen the bounds.
    """
    before, after = _before_and_after_the_floor(real_logbook)
    b, a = _cell_at(before, WEST_LANDING), _cell_at(after, WEST_LANDING)

    assert b.n_flights >= 10, "this is the most-used field; it should be well visited"
    assert b.mean_lift_ms < 0.2, (
        f"reads as flare-lift without the floor: {b.mean_lift_ms:+.2f} m/s "
        f"(measured -0.06 on 19 flights)"
    )
    assert a.mean_lift_ms > -0.2, (
        f"turns to sink with the floor: {a.mean_lift_ms:+.2f} m/s "
        f"(measured +0.20)"
    )


def test_the_floor_lifts_the_square_over_launch(real_logbook):
    """The takeoff square mixes the ground run with the air above it. With
    the ground samples gone it reads stronger, and its mean height above
    ground rises."""
    conn, pooled = real_logbook
    no_floor = replace(Config(), lift_map_min_agl_m=-10_000.0)
    before = heatmap.compute_heatmap(conn, no_floor, samples=pooled)
    after = heatmap.compute_heatmap(conn, Config(), samples=pooled)

    starts = [
        np.flatnonzero(pooled.flight_index == f)[0]
        for f in np.unique(pooled.flight_index)
    ]
    launch_lat = float(np.median(pooled.lat[starts]))
    launch_lon = float(np.median(pooled.lon[starts]))

    def nearest(result):
        return min(
            result.cells,
            key=lambda c: haversine(c.lat, c.lon, launch_lat, launch_lon),
        )

    was, now = nearest(before), nearest(after)
    assert now.mean_lift_ms > was.mean_lift_ms
    assert now.mean_agl_m > was.mean_agl_m
    assert now.seconds < was.seconds

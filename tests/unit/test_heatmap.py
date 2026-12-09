"""Pooling lift across flights onto a grid.

The grid maths is tested on constructed samples where the answer is known.
The thing most worth pinning is the confidence rule: a cell is only shown
when several separate flights visited it, because one flight's thermal is
one day's weather however many samples it contributed.
"""
from __future__ import annotations

import numpy as np
import pytest

from flightdebrief import heatmap, store
from flightdebrief.config import Config

LAT0, LON0 = 28.26, 83.93
M_PER_DEG_LAT = 110574.0


def samples(spec: list[tuple[float, float, float, int]], dt: float = 1.0):
    """Build arrays from (north_metres, east_metres, lift, flight) tuples."""
    m_per_deg_lon = 111320.0 * np.cos(np.radians(LAT0))
    lat = np.array([LAT0 + n / M_PER_DEG_LAT for n, _, _, _ in spec])
    lon = np.array([LON0 + e / m_per_deg_lon for _, e, _, _ in spec])
    lift = np.array([v for _, _, v, _ in spec], dtype=float)
    flight = np.array([f for _, _, _, f in spec], dtype=np.int32)
    return lat, lon, lift, np.full(len(spec), dt), np.full(len(spec), 1500.0), flight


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
    lat, lon, lift, dt, alt, flight = samples(
        [(0.0, 0.0, 4.0, 0), (10.0, 10.0, 0.0, 1), (20.0, 20.0, 0.0, 2)]
    )
    # The first sample represents 10 s, the others 1 s each.
    dt = np.array([10.0, 1.0, 1.0])
    cells, _ = heatmap.build_grid(lat, lon, lift, dt, alt, flight, 150.0, 3)
    # Unweighted this would be 1.33; weighted by time it is 3.33.
    assert cells[0].mean_lift_ms == pytest.approx(40 / 12)


def test_a_cell_of_zero_duration_still_reports_a_mean():
    lat, lon, lift, dt, alt, flight = samples(
        [(0.0, 0.0, 1.0, 0), (5.0, 5.0, 3.0, 1), (9.0, 9.0, 2.0, 2)]
    )
    cells, _ = heatmap.build_grid(
        lat, lon, lift, np.zeros(3), alt, flight, 150.0, 3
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
        empty, empty, empty, empty, empty, empty, 150.0, 3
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


# --- against the real logbook -------------------------------------------


@pytest.fixture(scope="module")
def real_heatmap(tmp_path_factory):
    from ..conftest import RAW_IGC

    path = tmp_path_factory.mktemp("heat") / "heat.db"
    conn = store.connect(path)
    results, _ = store.import_directory(RAW_IGC, conn)
    if len(results) < 3:
        pytest.skip("needs several real flights")
    return heatmap.compute_heatmap(conn, Config())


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

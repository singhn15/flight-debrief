"""Wind estimation.

The grid search is checked against a synthetic flight with a known wind
injected, which is the only way to know whether the fit is right -- on real
flights there is nothing to compare it against, which is exactly why the
module reports its confidence.
"""
from __future__ import annotations

import numpy as np
import pytest

from flightdebrief.config import Config
from flightdebrief.parser import Fix, FixSeries
from flightdebrief.segments import find_turns
from flightdebrief.series import compute_series
from flightdebrief.wind import estimate_wind

M_PER_DEG_LAT = 110574.0


def flight_in_wind(
    wind_from_deg: float,
    wind_ms: float,
    airspeed_ms: float = 9.5,
    n_circles: int = 6,
    period_s: int = 24,
) -> FixSeries:
    """A pilot circling at constant airspeed while the air moves.

    Ground track = airspeed circle + wind drift, which is what the grid
    search has to undo.
    """
    lat0, lon0 = 28.0, 83.0
    m_per_deg_lon = 111320.0 * np.cos(np.radians(lat0))

    # Wind vector points downwind (where the air is going).
    toward = np.radians((wind_from_deg + 180) % 360)
    wind_x = wind_ms * np.sin(toward)  # east
    wind_y = wind_ms * np.cos(toward)  # north

    x = y = 0.0
    fixes = []
    for t in range(n_circles * period_s):
        heading = 2 * np.pi * t / period_s
        x += (airspeed_ms * np.sin(heading) + wind_x)
        y += (airspeed_ms * np.cos(heading) + wind_y)
        fixes.append(
            Fix(
                t_s=t,
                lat=lat0 + y / M_PER_DEG_LAT,
                lon=lon0 + x / m_per_deg_lon,
                pressure_alt_m=1500.0 + t * 0.5,
                gnss_alt_m=1500.0 + t * 0.5,
                valid="A",
            )
        )
    return FixSeries.from_fixes(fixes)


@pytest.mark.parametrize(
    "from_deg,speed_ms",
    [(0.0, 4.0), (90.0, 3.0), (180.0, 5.0), (270.0, 3.5)],
)
def test_grid_search_recovers_an_injected_wind(from_deg, speed_ms):
    config = Config()
    fixes = flight_in_wind(from_deg, speed_ms)
    series = compute_series(fixes, config)
    turns = find_turns(fixes, series, config)
    wind = estimate_wind(fixes, series, turns, config)

    assert wind.speed_kmh == pytest.approx(speed_ms * 3.6, abs=2.0)
    # Compare bearings modulo 360 so 359 vs 1 isn't a 358-degree error.
    error = abs((wind.from_deg - from_deg + 180) % 360 - 180)
    assert error < 15, f"wind direction off by {error:.0f} deg"


def test_grid_search_recovers_the_airspeed():
    config = Config()
    fixes = flight_in_wind(90.0, 4.0, airspeed_ms=9.5)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
    assert wind.fitted_airspeed_kmh == pytest.approx(9.5 * 3.6, abs=4.0)


def test_calm_air_fits_near_zero_wind():
    config = Config()
    fixes = flight_in_wind(0.0, 0.0)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
    assert wind.speed_kmh < 3.0


def test_circle_drift_cross_check_runs_on_big_circles():
    config = Config()
    fixes = flight_in_wind(90.0, 4.0, n_circles=6)
    series = compute_series(fixes, config)
    turns = find_turns(fixes, series, config)
    wind = estimate_wind(fixes, series, turns, config)
    assert wind.circle_drifts, "expected drift estimates from the circles"
    assert wind.circle_drift_min_kmh is not None
    assert wind.circle_drift_max_kmh >= wind.circle_drift_min_kmh


def test_confidence_is_low_without_enough_circles():
    """A straight glide gives the fit nothing to work with. Saying so is the
    point -- the Brief's reference run reported a confident-looking number
    from exactly this situation."""
    config = Config()
    lat, alt = 28.0, 1500.0
    fixes = []
    for i in range(200):
        lat += 10.0 / M_PER_DEG_LAT
        alt -= 1.0
        fixes.append(
            Fix(t_s=i, lat=lat, lon=83.0, pressure_alt_m=alt, gnss_alt_m=alt, valid="A")
        )
    series_fixes = FixSeries.from_fixes(fixes)
    series = compute_series(series_fixes, config)
    turns = find_turns(series_fixes, series, config)
    wind = estimate_wind(series_fixes, series, turns, config)
    assert wind.confidence == "low"
    assert wind.disagreement_kmh is None


def test_disagreement_is_the_uncertainty_signal():
    config = Config()
    fixes = flight_in_wind(45.0, 4.0, n_circles=8)
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, find_turns(fixes, series, config), config)
    spread = wind.disagreement_kmh
    assert spread is not None and spread >= 0


def test_too_few_fixes_does_not_crash():
    config = Config()
    fixes = FixSeries.from_fixes(
        [
            Fix(t_s=i, lat=28.0, lon=83.0, pressure_alt_m=1500.0,
                gnss_alt_m=1500.0, valid="A")
            for i in range(5)
        ]
    )
    series = compute_series(fixes, config)
    wind = estimate_wind(fixes, series, [], config)
    assert np.isnan(wind.fitted_airspeed_kmh)
    assert wind.confidence == "low"

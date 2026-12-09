"""Where this pilot has found lift, pooled across every stored flight.

Each flight's vario is converted to air-relative lift by subtracting that
flight's own measured neutral-glide sink, which is what makes flights
comparable: the figure describes the air rather than the wing or the day's
loading. Those values are binned onto a fixed grid over the site.

The number that decides whether a cell means anything is **how many
separate flights visited it**, not how many samples landed in it. Three
hundred samples from one flight is one thermal on one day; thirty samples
from ten flights is a feature of the terrain. This is the same rule the
per-flight analysis uses for repeat encounters, applied across days.

Two limits worth stating before reading any map this produces:

- It only knows where the pilot flew. An empty cell means "never visited",
  not "no lift" -- and since pilots fly where they expect lift, the map
  partly reflects existing belief rather than testing it.
- It maps where thermals were *contacted*, which is downwind of whatever
  triggered them. Correcting for that needs height above terrain, which
  this project does not have yet.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

import numpy as np

from . import store
from .analysis import analyze
from .config import Config

DEFAULT_CELL_M = 150.0
DEFAULT_MIN_FLIGHTS = 3


@dataclass
class HeatCell:
    """One grid square, with enough context to judge whether to trust it."""

    lat: float  # centre
    lon: float
    lat_min: float  # bounds, so the UI can draw the square
    lat_max: float
    lon_min: float
    lon_max: float
    mean_lift_ms: float  # air-relative, time-weighted
    best_lift_ms: float  # 90th percentile, a good day in this cell
    seconds: float  # total time spent here across all flights
    n_flights: int  # distinct flights that visited -- the confidence signal
    mean_alt_m: float


@dataclass
class ClimbStart:
    """Where a worked climb began: the lowest point of contact, and the
    closest thing in this data to a thermal trigger."""

    lat: float
    lon: float
    alt_m: float
    gain_m: float
    flight_date: str | None
    start_utc: str


@dataclass
class Heatmap:
    cells: list[HeatCell]
    climb_starts: list[ClimbStart]
    cell_m: float
    min_flights: int
    n_flights: int
    n_samples: int
    total_hours: float
    # Cells that were visited but not often enough to show.
    n_cells_below_threshold: int
    # Site-wide median air-relative lift. Colour scales must be centred
    # here, not on zero: the pooled median is positive because a pilot
    # spends disproportionate time circling in rising air, so against a
    # zero midpoint almost every cell would read as lift. Centred on the
    # median, a cell's colour answers the useful question -- is this
    # better or worse than typical air at this site?
    median_lift_ms: float = 0.0
    warnings: list[str] = field(default_factory=list)

    def ranked(self, min_flights: int | None = None) -> list[HeatCell]:
        """Cells sorted strongest first, optionally held to a higher bar.

        Sorting on mean lift alone floats thin cells to the top -- two
        minutes spread over three flights can out-rank twenty minutes over
        ten. Raising `min_flights` is how to ask for the cells that have
        actually proved themselves.
        """
        floor = self.min_flights if min_flights is None else min_flights
        return [c for c in self.cells if c.n_flights >= floor]

    @property
    def bounds(self) -> dict[str, float] | None:
        if not self.cells:
            return None
        return {
            "lat_min": min(c.lat_min for c in self.cells),
            "lat_max": max(c.lat_max for c in self.cells),
            "lon_min": min(c.lon_min for c in self.cells),
            "lon_max": max(c.lon_max for c in self.cells),
        }


@dataclass
class PooledSamples:
    """Every flight's air-relative lift, pooled into flat arrays.

    This is the expensive artefact: producing it means re-parsing and
    re-analysing every IGC file, a few seconds for a season. Binning it
    onto a grid afterwards takes about ten milliseconds, so this is what
    callers should hold onto and reuse across different grid settings.
    """

    lat: np.ndarray
    lon: np.ndarray
    lift: np.ndarray
    dt: np.ndarray
    alt: np.ndarray
    flight_index: np.ndarray
    n_flights: int
    climb_starts: list[ClimbStart]
    median_lift_ms: float
    warnings: list[str]

    def __len__(self) -> int:
        return len(self.lat)


@dataclass
class _FlightSamples:
    """One flight reduced to what the grid needs."""

    lat: np.ndarray
    lon: np.ndarray
    lift: np.ndarray  # air-relative, m/s
    dt: np.ndarray  # seconds each sample represents
    alt: np.ndarray
    altitude_source: str
    climb_starts: list[ClimbStart]


def _samples_for(path, config: Config, flight_date: str | None) -> _FlightSamples | None:
    """Analyse one flight and extract its air-relative lift samples."""
    analysis = analyze(path, config)
    baseline = analysis.metrics.baseline_sink_ms
    if baseline is None or np.isnan(baseline):
        # Without a neutral-glide sink there is nothing to measure the air
        # against, so this flight cannot contribute.
        return None

    fixes = analysis.airborne_fixes
    series = analysis.airborne_series

    dt = series.dt_s.copy()
    dt[0] = 0.0

    starts = [
        ClimbStart(
            lat=opp.lat,
            lon=opp.lon,
            alt_m=opp.alt_m,
            gain_m=opp.alt_change_m,
            flight_date=flight_date,
            start_utc=opp.start_utc,
        )
        for opp in analysis.opportunities.worked
    ]

    return _FlightSamples(
        lat=fixes.lat,
        lon=fixes.lon,
        lift=series.vario_ms - baseline,
        dt=dt,
        alt=fixes.pressure_alt_m,
        altitude_source=analysis.altitude_source,
        climb_starts=starts,
    )


def build_grid(
    lat: np.ndarray,
    lon: np.ndarray,
    lift: np.ndarray,
    dt: np.ndarray,
    alt: np.ndarray,
    flight_index: np.ndarray,
    cell_m: float,
    min_flights: int,
) -> tuple[list[HeatCell], int]:
    """Bin samples onto a grid. Pure maths, no database.

    Returns the cells that clear `min_flights`, and how many were dropped
    for not clearing it.
    """
    if len(lat) == 0:
        return [], 0

    # A local metres grid anchored at the south-west corner of the data.
    lat0 = float(lat.min())
    lon0 = float(lon.min())
    m_per_deg_lat = 110574.0
    m_per_deg_lon = 111320.0 * float(np.cos(np.radians(lat.mean())))

    ix = np.floor((lon - lon0) * m_per_deg_lon / cell_m).astype(np.int64)
    iy = np.floor((lat - lat0) * m_per_deg_lat / cell_m).astype(np.int64)
    # One integer key per cell, so the whole grid reduces with a single
    # sort rather than a Python loop over tens of thousands of samples.
    key = ix * 1_000_000 + iy

    order = np.argsort(key, kind="stable")
    boundaries = np.flatnonzero(np.diff(key[order])) + 1
    groups = np.split(order, boundaries)

    cells: list[HeatCell] = []
    below = 0
    for group in groups:
        n_flights = int(len(np.unique(flight_index[group])))
        if n_flights < min_flights:
            below += 1
            continue

        weights = dt[group]
        values = lift[group]
        total = float(weights.sum())
        # A sample with no elapsed time says nothing about how long the
        # pilot spent in that air; fall back to equal weights if a whole
        # cell is like that.
        mean = (
            float(np.average(values, weights=weights))
            if total > 0
            else float(values.mean())
        )

        cell_ix = int(ix[group[0]])
        cell_iy = int(iy[group[0]])
        lon_min = lon0 + cell_ix * cell_m / m_per_deg_lon
        lon_max = lon0 + (cell_ix + 1) * cell_m / m_per_deg_lon
        lat_min = lat0 + cell_iy * cell_m / m_per_deg_lat
        lat_max = lat0 + (cell_iy + 1) * cell_m / m_per_deg_lat

        cells.append(
            HeatCell(
                lat=(lat_min + lat_max) / 2,
                lon=(lon_min + lon_max) / 2,
                lat_min=lat_min,
                lat_max=lat_max,
                lon_min=lon_min,
                lon_max=lon_max,
                mean_lift_ms=mean,
                best_lift_ms=float(np.percentile(values, 90)),
                seconds=total,
                n_flights=n_flights,
                mean_alt_m=float(alt[group].mean()),
            )
        )

    cells.sort(key=lambda c: -c.mean_lift_ms)
    return cells, below


def collect_samples(
    conn: sqlite3.Connection, config: Config | None = None
) -> PooledSamples:
    """Re-read every stored flight and pool its air-relative lift.

    The slow part of the whole feature. Hold the result and re-bin it
    rather than calling this again for a different grid size.
    """
    config = config or Config()
    collected: list[_FlightSamples] = []
    missing_files = 0
    gnss_flights = 0

    for record in store.list_flights(conn):
        full = store.get_flight(conn, record["id"])
        if full is None:
            continue
        source = store.resolve_source(full)
        if source is None:
            missing_files += 1
            continue
        try:
            samples = _samples_for(source, config, record.get("flight_date"))
        except (OSError, ValueError):
            missing_files += 1
            continue
        if samples is None:
            continue
        if samples.altitude_source == "gnss":
            gnss_flights += 1
        collected.append(samples)

    warnings: list[str] = []
    if missing_files:
        warnings.append(
            f"{missing_files} flight(s) skipped: their IGC files could not be read."
        )
    if gnss_flights:
        warnings.append(
            f"{gnss_flights} flight(s) have no barometer and used GPS altitude, "
            "so their climb rates are noisier than the rest."
        )

    if not collected:
        empty = np.array([])
        return PooledSamples(
            lat=empty,
            lon=empty,
            lift=empty,
            dt=empty,
            alt=empty,
            flight_index=empty,
            n_flights=0,
            climb_starts=[],
            median_lift_ms=0.0,
            warnings=warnings or ["No flights available to map."],
        )

    lift = np.concatenate([s.lift for s in collected])
    return PooledSamples(
        lat=np.concatenate([s.lat for s in collected]),
        lon=np.concatenate([s.lon for s in collected]),
        lift=lift,
        dt=np.concatenate([s.dt for s in collected]),
        alt=np.concatenate([s.alt for s in collected]),
        flight_index=np.concatenate(
            [np.full(len(s.lat), i, dtype=np.int32) for i, s in enumerate(collected)]
        ),
        n_flights=len(collected),
        climb_starts=[c for s in collected for c in s.climb_starts],
        median_lift_ms=float(np.median(lift)),
        warnings=warnings,
    )


def compute_heatmap(
    conn: sqlite3.Connection,
    config: Config | None = None,
    cell_m: float = DEFAULT_CELL_M,
    min_flights: int = DEFAULT_MIN_FLIGHTS,
    samples: PooledSamples | None = None,
) -> Heatmap:
    """Bin pooled lift onto a grid over the site.

    Pass `samples` to reuse an earlier pooling: binning costs milliseconds
    where pooling costs seconds, so a caller changing grid settings should
    never pay for the pooling twice.
    """
    pooled = samples if samples is not None else collect_samples(conn, config)

    if pooled.n_flights == 0:
        return Heatmap(
            cells=[],
            climb_starts=[],
            cell_m=cell_m,
            min_flights=min_flights,
            n_flights=0,
            n_samples=0,
            total_hours=0.0,
            n_cells_below_threshold=0,
            median_lift_ms=0.0,
            warnings=pooled.warnings,
        )

    cells, below = build_grid(
        pooled.lat,
        pooled.lon,
        pooled.lift,
        pooled.dt,
        pooled.alt,
        pooled.flight_index,
        cell_m,
        min_flights,
    )

    return Heatmap(
        cells=cells,
        climb_starts=pooled.climb_starts,
        cell_m=cell_m,
        min_flights=min_flights,
        n_flights=pooled.n_flights,
        n_samples=len(pooled),
        total_hours=float(pooled.dt.sum()) / 3600.0,
        n_cells_below_threshold=below,
        median_lift_ms=pooled.median_lift_ms,
        warnings=pooled.warnings,
    )

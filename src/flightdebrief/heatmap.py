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

Height above ground is part of a cell's identity, not just a number it
carries. Pooling by horizontal position alone puts a trigger worked at 80 m
over a spur in the same square as a drifting thermal crossed 400 m higher --
identical coordinates, opposite advice. So a band is selected before
binning, and the same square in two bands is two different cells with their
own means and their own flight counts.

That the bands differ is not an assumption. Over this logbook's 15.6
airborne hours the air-relative lift rises monotonically with height above
ground, on the median (+0.06, +0.23, +0.31 m/s) and on the time-weighted
mean (+0.13, +0.29, +0.38 m/s) alike. Low air really is worse air here, and
a mixed square averages that away: 83 of the 281 squares on the mixed map
appear in more than one band, and the widest of them spans 1.1 m/s between
its low and high cells.

Two limits worth stating before reading any map this produces:

- It only knows where the pilot flew. An empty cell means "never visited",
  not "no lift" -- and since pilots fly where they expect lift, the map
  partly reflects existing belief rather than testing it.
- It maps where thermals were *contacted*, which is downwind of whatever
  triggered them. The height bands are the handle on that: a low band cell
  sits close to whatever set the thermal off, while a high band cell has
  drifted an unknown distance from it.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field, replace

import numpy as np

from . import store
from .analysis import analyze
from .config import Config
from .terrain import ElevationModel

DEFAULT_CELL_M = 150.0
DEFAULT_MIN_FLIGHTS = 3

# Which height band to map, as the API and the UI name them.
#
# Three bands rather than equal-width slices, and the reason is in the data
# rather than in taste. Time against height above ground is strongly
# bottom-heavy here -- median 133 m, 95th percentile 359 m, nothing above
# 549 m -- so equal-width bands buy resolution where there is no data and
# throw it away where there is. At a 150 m band width the 300-450 m band
# yields exactly one square that clears a three-flight bar and the 450 m+
# band yields none, which is a filter that hides the map rather than
# splitting it. Boundaries placed where the time actually is keep all three
# bands usable (144 / 146 / 41 squares at 150 m cells on this logbook).
#
# The three also mean something to a pilot, which equal slices would not:
#
#   low   on the terrain. Ridge lift and triggers, nowhere to go but the
#         slope, and the square really does point at the ground feature.
#   mid   clear of the slope but still over the spur that made the thermal.
#         The normal working band.
#   high  free of the terrain. The thermal has drifted from its trigger, so
#         the position says where it was crossed, not where it came from.
#
# `all` is the whole pooled set with heights mixed, which is the map this
# module drew before bands existed. `unknown` is the samples with no
# elevation data under them: they are kept and reachable rather than
# silently dropped, because a cold tile cache must not make flights vanish.
HEIGHT_BANDS = ("all", "low", "mid", "high", "unknown")
DEFAULT_BAND = "all"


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
    # Height above ground in this cell, None where no elevation data covers
    # it. None rather than NaN because this goes out as JSON, where NaN is
    # not a value the frontend's parser accepts.
    mean_agl_m: float | None = None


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
    #
    # With a height band selected this is that band's median, not the
    # site's. The comparison class has to match what is on screen: low air
    # is systematically worse than high air here, so colouring the low band
    # against the whole-site median paints all of it as sink and stops it
    # discriminating between its own squares. `site_median_lift_ms` keeps
    # the unfiltered figure alongside so the shift is visible rather than
    # hidden.
    median_lift_ms: float = 0.0
    site_median_lift_ms: float = 0.0
    # Flights in the logbook, as opposed to `n_flights` which counts only
    # the ones that contributed to the band on screen. An empty band and an
    # empty logbook need different words, and this is what tells them apart.
    site_n_flights: int = 0

    # Which band these cells describe, and the thresholds that defined it,
    # so the UI labels its own controls from the backend rather than
    # repeating the numbers and drifting out of step.
    band: str = DEFAULT_BAND
    min_agl_m: float = 0.0
    low_band_top_m: float = 0.0
    mid_band_top_m: float = 0.0
    # Excluded by the clearance floor, and so never in any band.
    seconds_below_floor: float = 0.0
    # Samples with no elevation data under them. These are in `all` and in
    # `unknown` but in none of the height bands, which is the graceful
    # degradation: a flight over a missing tile still appears on the map,
    # it just cannot be sorted by height.
    n_samples_no_agl: int = 0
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
    # Height above ground per sample, NaN where no elevation data covers
    # it. Sampled here, in the expensive stage, because it costs a tile
    # lookup per fix; the band split downstream is then pure comparison
    # and stays as cheap as the re-bin it has to live inside.
    agl: np.ndarray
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
    agl: np.ndarray
    altitude_source: str
    climb_starts: list[ClimbStart]


def _samples_for(
    path,
    config: Config,
    flight_date: str | None,
    elevation: ElevationModel,
) -> _FlightSamples | None:
    """Analyse one flight and extract its air-relative lift samples."""
    analysis = analyze(path, config, elevation)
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
        # Already calibrated and already sliced to the airborne window by
        # analyze(), so it lines up with `fixes` index for index. Taking
        # terrain.profile() again here would re-sample every tile and get
        # the same answer -- and would have to redo the launch calibration,
        # which needs the ground time that `fixes` has had trimmed off.
        agl=analysis.terrain_profile.agl_m,
        altitude_source=analysis.altitude_source,
        climb_starts=starts,
    )


def band_mask(agl: np.ndarray, band: str, config: Config) -> np.ndarray:
    """Which samples belong to `band`. Pure comparison, no database.

    Band membership is applied by selecting samples before binning rather
    than by widening the grid key. The two are the same arithmetic, but
    only one band is ever drawn at a time, and a selected band has to get
    its own flight count: the confidence rule asks how many separate
    flights visited *this square at this height*, and a key-widening
    version would have to subset the result anyway to answer that.

    `all` keeps everything the clearance floor allows, heights mixed.
    Samples with no elevation data under them survive it -- they cannot be
    shown to be near the ground, and dropping them would make a flight
    over a missing tile disappear from the map with no trace.
    """
    if band not in HEIGHT_BANDS:
        raise ValueError(f"unknown height band {band!r}; expected {HEIGHT_BANDS}")

    agl = np.asarray(agl, dtype=float)
    known = np.isfinite(agl)
    if band == "unknown":
        return ~known

    # NaN fails every comparison, so the floor has to spare the unknowns
    # explicitly rather than by accident.
    clear = ~known | (agl >= config.lift_map_min_agl_m)
    if band == "all":
        return clear
    if band == "low":
        return known & clear & (agl < config.lift_map_low_band_top_m)
    if band == "mid":
        return (
            known
            & (agl >= config.lift_map_low_band_top_m)
            & (agl < config.lift_map_mid_band_top_m)
        )
    return known & (agl >= config.lift_map_mid_band_top_m)


M_PER_DEG_LAT = 110574.0


@dataclass(frozen=True)
class GridFrame:
    """Where the grid's south-west corner sits, and how wide a degree of
    longitude is here. Separate from `build_grid` for one reason: the frame
    has to be derived from the WHOLE pooled set, never from the subset being
    binned.

    Deriving it from the subset is the obvious shortcut and it is wrong.
    Selecting a height band moves the south-westmost sample, which slides
    the whole lattice by a fraction of a cell -- so the low band and the
    high band land on grids offset from each other and "the same square at
    two heights" stops being the same square at all. That showed up as
    every one of 281 squares appearing in exactly one band, which looked
    like a clean split and was actually two misaligned grids.
    """

    lat0: float
    lon0: float
    m_per_deg_lon: float

    @classmethod
    def over(cls, lat: np.ndarray, lon: np.ndarray) -> "GridFrame":
        return cls(
            lat0=float(lat.min()),
            lon0=float(lon.min()),
            m_per_deg_lon=111320.0 * float(np.cos(np.radians(lat.mean()))),
        )


def build_grid(
    lat: np.ndarray,
    lon: np.ndarray,
    lift: np.ndarray,
    dt: np.ndarray,
    alt: np.ndarray,
    agl: np.ndarray,
    flight_index: np.ndarray,
    cell_m: float,
    min_flights: int,
    frame: GridFrame | None = None,
) -> tuple[list[HeatCell], int]:
    """Bin samples onto a grid. Pure maths, no database.

    Returns the cells that clear `min_flights`, and how many were dropped
    for not clearing it. `frame` fixes the lattice; without one it is taken
    from these samples, which is only safe when these samples are all of
    them.
    """
    if len(lat) == 0:
        return [], 0

    # A local metres grid anchored at the south-west corner of the data.
    frame = frame or GridFrame.over(lat, lon)
    lat0 = frame.lat0
    lon0 = frame.lon0
    m_per_deg_lat = M_PER_DEG_LAT
    m_per_deg_lon = frame.m_per_deg_lon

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
                mean_agl_m=_mean_agl(agl[group]),
            )
        )

    cells.sort(key=lambda c: -c.mean_lift_ms)
    return cells, below


def _mean_agl(values: np.ndarray) -> float | None:
    """Mean height above ground, or None if nothing in the cell has one.

    Partial coverage averages the fixes that do have elevation data rather
    than poisoning the whole cell to None -- but a cell with none at all
    reports None, never a zero that would read as ground level.
    """
    known = np.isfinite(values)
    return float(values[known].mean()) if known.any() else None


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
    no_terrain_flights = 0

    # One cache-only model for the whole pooling pass. Cache-only because
    # this runs inside a page request and a request must never block on a
    # 19 MB download -- `import` is the one command that fetches. One
    # model rather than one per flight because it holds decoded tiles in
    # memory, so a season flown from a single site gunzips the tile once
    # instead of 28 times.
    elevation = ElevationModel(allow_fetch=False)

    for record in store.list_flights(conn):
        full = store.get_flight(conn, record["id"])
        if full is None:
            continue
        source = store.resolve_source(full)
        if source is None:
            missing_files += 1
            continue
        try:
            samples = _samples_for(
                source, config, record.get("flight_date"), elevation
            )
        except (OSError, ValueError):
            missing_files += 1
            continue
        if samples is None:
            continue
        if samples.altitude_source == "gnss":
            gnss_flights += 1
        if not np.isfinite(samples.agl).any():
            no_terrain_flights += 1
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
    if no_terrain_flights:
        # Named, not silently absent. These flights are on the map with
        # heights mixed and under "no terrain data", and nowhere else --
        # so a height band that looks thin may be thin for this reason.
        warnings.append(
            f"{no_terrain_flights} flight(s) have no elevation data, so they "
            "appear only with heights mixed and under 'no terrain data'. "
            "Re-import them to fetch the missing terrain tiles."
        )

    if not collected:
        empty = np.array([])
        return PooledSamples(
            lat=empty,
            lon=empty,
            lift=empty,
            dt=empty,
            alt=empty,
            agl=empty,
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
        agl=np.concatenate([s.agl for s in collected]),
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
    band: str = DEFAULT_BAND,
) -> Heatmap:
    """Bin pooled lift onto a grid over the site.

    Pass `samples` to reuse an earlier pooling: binning costs milliseconds
    where pooling costs seconds, so a caller changing grid settings should
    never pay for the pooling twice. `band` belongs to this cheap stage on
    purpose -- height above ground is sampled once, during pooling, and
    changing which band is shown is then a comparison over arrays that are
    already in memory.
    """
    config = config or Config()
    pooled = samples if samples is not None else collect_samples(conn, config)
    # Validated before the empty-database shortcut, so a bad band name is
    # an error on an empty logbook too rather than only once there is data.
    if band not in HEIGHT_BANDS:
        raise ValueError(f"unknown height band {band!r}; expected {HEIGHT_BANDS}")

    shape = Heatmap(
        cells=[],
        climb_starts=[],
        cell_m=cell_m,
        min_flights=min_flights,
        n_flights=0,
        n_samples=0,
        total_hours=0.0,
        n_cells_below_threshold=0,
        median_lift_ms=0.0,
        site_median_lift_ms=pooled.median_lift_ms,
        site_n_flights=pooled.n_flights,
        band=band,
        min_agl_m=config.lift_map_min_agl_m,
        low_band_top_m=config.lift_map_low_band_top_m,
        mid_band_top_m=config.lift_map_mid_band_top_m,
        warnings=pooled.warnings,
    )
    if pooled.n_flights == 0:
        return shape

    keep = band_mask(pooled.agl, band, config)
    floor_dropped = ~band_mask(pooled.agl, "all", config)

    if not keep.any():
        # A band with nothing in it is a real answer -- "you have never
        # flown here at that height" -- so it returns an empty map with
        # the logbook's own counts intact rather than falling back to
        # another band and pretending the filter did something.
        return replace(
            shape,
            seconds_below_floor=float(pooled.dt[floor_dropped].sum()),
            n_samples_no_agl=int((~np.isfinite(pooled.agl)).sum()),
        )

    cells, below = build_grid(
        pooled.lat[keep],
        pooled.lon[keep],
        pooled.lift[keep],
        pooled.dt[keep],
        pooled.alt[keep],
        pooled.agl[keep],
        pooled.flight_index[keep],
        cell_m,
        min_flights,
        # Framed on every pooled sample, not on the selected band, so a
        # square keeps its position and identity as the band changes.
        frame=GridFrame.over(pooled.lat, pooled.lon),
    )

    return replace(
        shape,
        cells=cells,
        climb_starts=pooled.climb_starts,
        # Flights that contributed nothing to this band do not count
        # towards it: the headline figure has to describe what is drawn.
        n_flights=int(len(np.unique(pooled.flight_index[keep]))),
        n_samples=int(keep.sum()),
        total_hours=float(pooled.dt[keep].sum()) / 3600.0,
        n_cells_below_threshold=below,
        median_lift_ms=float(np.median(pooled.lift[keep])),
        seconds_below_floor=float(pooled.dt[floor_dropped].sum()),
        n_samples_no_agl=int((~np.isfinite(pooled.agl)).sum()),
    )

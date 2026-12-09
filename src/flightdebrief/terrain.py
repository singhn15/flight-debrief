"""Ground elevation under the track, and height above it.

An IGC file carries two altitudes -- pressure altitude on the 1013.25 hPa
ISA datum, and GNSS altitude on the WGS84 ellipsoid -- and neither one knows
what is underneath the glider. The format has no AGL field and no extension
code for one, because a logger has no terrain database. Flight computers
that display height above ground carry their own and do not write the result
to the file. So AGL has to be reconstructed here, from an elevation model.

The model is SRTM at 1 arc-second, fetched from the public
`elevation-tiles-prod` skadi bucket. Each tile is one degree square:
3601x3601 big-endian int16, row 0 along the northern edge, gzipped. That
decodes with gzip and numpy, which is the reason this source was chosen over
the prettier alternatives -- the Copernicus GeoTIFFs would have meant
rasterio and GDAL, and the terrarium PNG tiles would have meant an image
decoder plus a web-mercator reprojection, to arrive at the same SRTM numbers.
One tile covers roughly 111 km by 98 km, so a season flown from one site
needs a single 19 MB download, cached on disk thereafter.

Absolute accuracy is deliberately not relied on. Measured against known
elevations around Pokhara this data reads within a couple of metres at the
valley floor but tens of metres out elsewhere, and a 30 m grid averages a
sharp summit downward by hundreds of metres. Rather than trust the datum,
`profile()` calibrates against the one height that is known for certain --
the pilot is standing on the ground before launch -- and then reports how
far off the landing comes out as an independent check. See `profile()`.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import gzip
import os
from pathlib import Path
import urllib.error
import urllib.request
import warnings

import numpy as np

from .geo import haversine
from .parser import FixSeries

BASE_URL = "https://s3.amazonaws.com/elevation-tiles-prod/skadi"
TILE_SIDE = 3601  # 3600 one-arc-second cells, plus a shared edge row/column
VOID = -32768  # SRTM's no-data marker
FETCH_TIMEOUT_S = 120.0

# How much ground time at each end of the file to average when working out
# the altitude offset and the closing error. Long enough to be robust to a
# noisy fix or two, short enough to stay on the ground.
GROUND_SAMPLE_S = 10.0

# Terrain source identifiers, as they appear in an Analysis.
SRTM = "srtm-1arcsec"
NONE = "none"


def cache_dir() -> Path:
    """Where downloaded tiles live.

    Outside the project tree on purpose: tiles are large, shared between
    every flight from the same region, and worth keeping across a `git
    clean`. Override with FLIGHTDEBRIEF_TERRAIN_CACHE.
    """
    env = os.environ.get("FLIGHTDEBRIEF_TERRAIN_CACHE")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".cache" / "flightdebrief" / "terrain"


def tile_name(tile_lat: int, tile_lon: int) -> str:
    """SRTM tile name for the one-degree square whose SW corner this is."""
    ns = "N" if tile_lat >= 0 else "S"
    ew = "E" if tile_lon >= 0 else "W"
    return f"{ns}{abs(tile_lat):02d}{ew}{abs(tile_lon):03d}"


@dataclass
class ElevationModel:
    """Samples ground elevation, fetching and caching tiles as needed.

    Holds decoded tiles in memory, so repeated sampling across a season of
    flights from one site touches the network once and the disk once.
    """

    allow_fetch: bool = True
    cache: Path | None = None
    warnings: list[str] = field(default_factory=list)
    _tiles: dict[tuple[int, int], np.ndarray | None] = field(
        default_factory=dict, repr=False
    )

    @classmethod
    def from_grids(cls, grids: dict[tuple[int, int], np.ndarray]) -> "ElevationModel":
        """An offline model backed by in-memory tiles, keyed by the integer
        (lat, lon) of each one-degree square's south-west corner.

        Lets tests exercise the whole terrain path against a known surface
        without touching the network, and leaves room for a different
        elevation source later without changing any caller.
        """
        model = cls(allow_fetch=False)
        model._tiles = dict(grids)
        return model

    def __post_init__(self) -> None:
        if self.cache is None:
            self.cache = cache_dir()
        if os.environ.get("FLIGHTDEBRIEF_TERRAIN_OFFLINE"):
            self.allow_fetch = False

    # --- tiles ----------------------------------------------------------

    def _decode(self, raw: bytes) -> np.ndarray:
        """Gunzip one HGT tile into a float grid, voids as NaN."""
        flat = np.frombuffer(gzip.decompress(raw), dtype=">i2")
        side = int(round(len(flat) ** 0.5))
        if side * side != len(flat):
            raise ValueError(
                f"elevation tile is {len(flat)} samples, which is not square"
            )
        grid = flat.reshape(side, side).astype(np.float32)
        grid[grid == VOID] = np.nan
        return grid

    def _load(self, tile_lat: int, tile_lon: int) -> np.ndarray | None:
        """Fetch or read one tile. None means no coverage available."""
        name = tile_name(tile_lat, tile_lon)
        path = self.cache / f"{name}.hgt.gz"

        if path.exists():
            try:
                return self._decode(path.read_bytes())
            except (OSError, ValueError, EOFError) as exc:
                # A truncated download would otherwise poison the cache
                # forever, so drop it and fall through to re-fetching.
                self.warnings.append(f"Discarded a corrupt {name} tile: {exc}")
                path.unlink(missing_ok=True)

        if not self.allow_fetch:
            self.warnings.append(
                f"No cached elevation data for {name} and fetching is "
                "disabled, so height above ground is unavailable there."
            )
            return None

        url = f"{BASE_URL}/{name[:3]}/{name}.hgt.gz"
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "flightdebrief"}
            )
            with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_S) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                # SRTM stops at 60 degrees north and skips open ocean.
                self.warnings.append(
                    f"No elevation data published for {name} (ocean, or "
                    "outside SRTM's 60N-56S coverage)."
                )
            else:
                self.warnings.append(f"Could not fetch {name}: HTTP {exc.code}")
            return None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            self.warnings.append(
                f"Could not fetch elevation tile {name} ({exc}); height "
                "above ground is unavailable for this flight."
            )
            return None

        try:
            grid = self._decode(raw)
        except (ValueError, OSError, EOFError) as exc:
            self.warnings.append(f"Elevation tile {name} did not decode: {exc}")
            return None

        self.cache.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        tmp.write_bytes(raw)
        tmp.replace(path)  # atomic, so a killed process leaves no half tile
        return grid

    def _tile(self, tile_lat: int, tile_lon: int) -> np.ndarray | None:
        key = (tile_lat, tile_lon)
        if key not in self._tiles:
            self._tiles[key] = self._load(*key)
        return self._tiles[key]

    # --- sampling -------------------------------------------------------

    def _tile_keys(self, lat: np.ndarray, lon: np.ndarray) -> set[tuple[int, int]]:
        good = np.isfinite(lat) & np.isfinite(lon)
        if not good.any():
            return set()
        tile_lat = np.floor(lat[good]).astype(int)
        tile_lon = np.floor(lon[good]).astype(int)
        return set(zip(tile_lat.tolist(), tile_lon.tolist()))

    def sample(self, lat, lon) -> np.ndarray:
        """Ground elevation in metres at each position, NaN where unknown.

        Bilinear between the four surrounding posts. NaN rather than zero
        wherever the answer isn't known -- a missing tile, a void in the
        data, or a fix with no position -- because a zero here would read as
        sea level and quietly turn into a 1600 m error.
        """
        lat = np.asarray(lat, dtype=float)
        lon = np.asarray(lon, dtype=float)
        out = np.full(lat.shape, np.nan)

        for tile_lat, tile_lon in self._tile_keys(lat, lon):
            grid = self._tile(tile_lat, tile_lon)
            if grid is None:
                continue
            here = (np.floor(lat) == tile_lat) & (np.floor(lon) == tile_lon)
            out[here] = _bilinear(grid, lat[here], lon[here], tile_lat, tile_lon)
        return out


def _bilinear(
    grid: np.ndarray, lat: np.ndarray, lon: np.ndarray, tile_lat: int, tile_lon: int
) -> np.ndarray:
    """Interpolate within one tile. Row 0 is the tile's northern edge."""
    cells = grid.shape[0] - 1
    y = (tile_lat + 1.0 - lat) * cells
    x = (lon - tile_lon) * cells

    # Clamped so a point sitting exactly on the far edge interpolates from
    # the last pair of posts instead of indexing past the end.
    y0 = np.clip(np.floor(y), 0, cells - 1).astype(int)
    x0 = np.clip(np.floor(x), 0, cells - 1).astype(int)
    fy = y - y0
    fx = x - x0

    return (
        grid[y0, x0] * (1 - fy) * (1 - fx)
        + grid[y0, x0 + 1] * (1 - fy) * fx
        + grid[y0 + 1, x0] * fy * (1 - fx)
        + grid[y0 + 1, x0 + 1] * fy * fx
    )


@dataclass
class TerrainProfile:
    """Ground elevation under a flight, and calibrated height above it."""

    ground_elev_m: np.ndarray  # DEM under each fix, NaN where unknown
    agl_m: np.ndarray  # calibrated height above ground, NaN where unknown
    offset_m: float  # added to recorded altitude to put launch on the ground
    closure_error_m: float  # AGL at landing; should be near zero
    coverage: float  # fraction of fixes with elevation data
    source: str  # SRTM or NONE
    altitude_channel: str  # 'gnss' or 'pressure' -- see choose_altitude()
    warnings: list[str] = field(default_factory=list)

    def slice(self, start: int, stop: int) -> "TerrainProfile":
        """Inclusive-start, inclusive-stop slice, matching FixSeries.slice."""
        s = slice(start, stop + 1)
        return TerrainProfile(
            ground_elev_m=self.ground_elev_m[s],
            agl_m=self.agl_m[s],
            offset_m=self.offset_m,
            closure_error_m=self.closure_error_m,
            coverage=self.coverage,
            source=self.source,
            altitude_channel=self.altitude_channel,
            warnings=self.warnings,
        )


def _empty_profile(
    n: int, warnings: list[str], channel: str = NONE
) -> TerrainProfile:
    return TerrainProfile(
        ground_elev_m=np.full(n, np.nan),
        agl_m=np.full(n, np.nan),
        offset_m=float("nan"),
        closure_error_m=float("nan"),
        coverage=0.0,
        source=NONE,
        altitude_channel=channel,
        warnings=warnings,
    )


def choose_altitude(fixes: FixSeries) -> tuple[np.ndarray, str]:
    """Pick the altitude channel to measure terrain clearance against.

    GNSS altitude, wherever it is usable -- which is the opposite of the
    choice the rest of the pipeline makes, and deliberately so.

    Pressure altitude is the better channel for *rates*. It is smooth, so
    differentiating it gives a usable vario, and a slowly drifting datum
    cancels out of a climb rate entirely.

    It is the worse channel for *absolute* height, because it assumes a
    standard atmosphere. Warm air is less dense, so a given drop in pressure
    spans more real height than the logger reports, and the error grows with
    the height difference from wherever the reading was calibrated. That is
    not a constant, so no single offset removes it.

    Measured on this project's 28 flights, calibrating at launch and flying
    down to the valley left the barometric channel closing 44 m out at
    landing while the geometric channel closed 7 m out. Solving the
    residual back for temperature gave a median 23.6 C at the valley floor,
    which is a plausible Pokhara winter afternoon rather than a fitted
    fudge -- so the discrepancy really is the standard-atmosphere
    assumption, and the fix is to stop relying on it for absolute height.

    GNSS altitude is noisier, but noise averages out over the ten-second
    calibration window and matters far less for terrain clearance than a
    systematic 40 m does.
    """
    gnss = fixes.gnss_alt_m
    usable = np.isfinite(gnss)
    if usable.sum() >= 2 and float(np.std(gnss[usable])) > 1.0:
        return gnss, "gnss"
    return fixes.pressure_alt_m, "pressure"


def _ground_window(t_s: np.ndarray, at_start: bool) -> np.ndarray:
    """Boolean mask over the first (or last) GROUND_SAMPLE_S of the file."""
    if len(t_s) == 0:
        return np.zeros(0, dtype=bool)
    if at_start:
        return t_s <= t_s[0] + GROUND_SAMPLE_S
    return t_s >= t_s[-1] - GROUND_SAMPLE_S


def profile(
    fixes: FixSeries,
    model: ElevationModel,
    had_ground_time: bool = True,
    alt_m: np.ndarray | None = None,
) -> TerrainProfile:
    """Ground elevation and height above it, for the WHOLE flight.

    Pass the full fix series, not the airborne slice: the calibration needs
    the ground time at each end, and the caller can slice the result.

    Neither recorded altitude can be believed in absolute terms. Pressure
    altitude sits on the 1013.25 hPa datum rather than the day's QNH, GNSS
    altitude sits on the WGS84 ellipsoid rather than the geoid the elevation
    model uses, both carry a device bias, and the model itself is tens of
    metres out in steep ground. Together that is easily a 50 m error, which
    is most of a ridge.

    What *is* known is that the pilot was standing on the ground before
    launch. So the recorded altitude is shifted by a single constant that
    puts the pre-launch fixes at the model's launch elevation, which absorbs
    the pressure datum, the geoid difference, the device bias and the model's
    local error in one go.

    That leaves the landing as a free check: with the offset fitted only at
    launch, height above ground at touchdown should come out near zero, and
    `closure_error_m` says how near. It is reported rather than corrected on
    purpose. Fitting both an offset and a scale factor to the two ends would
    drive this residual to zero by construction -- and a number that is zero
    by construction measures nothing. Keeping one free parameter keeps one
    honest check.

    The residual is mostly the part a constant cannot fix: pressure altitude
    is compressed or stretched by the day's temperature, so a flight landing
    far below launch accumulates error with the height lost, around 40 m for
    a 800 m descent on a day 15 K warmer than standard.
    """
    n = len(fixes)
    if n == 0:
        return _empty_profile(0, [])

    if alt_m is None:
        alt_m, channel = choose_altitude(fixes)
    else:
        channel = "supplied"

    warnings = list(model.warnings)
    ground = model.sample(fixes.lat, fixes.lon)
    known = np.isfinite(ground)
    coverage = float(known.mean())

    if coverage == 0.0:
        warnings.append(
            "No elevation data covers this flight, so every height here is "
            "measured from launch rather than from the ground."
        )
        return _empty_profile(n, warnings, channel)

    alt_m = np.asarray(alt_m, dtype=float)
    launch_window = _ground_window(fixes.t_s, at_start=True) & known & np.isfinite(alt_m)
    if not launch_window.any():
        warnings.append(
            "The start of this log has no fix with both an altitude and "
            "elevation data, so height above ground could not be calibrated."
        )
        return _empty_profile(n, warnings, channel)

    offset = float(np.median(ground[launch_window] - alt_m[launch_window]))
    agl = alt_m + offset - ground

    landing_window = _ground_window(fixes.t_s, at_start=False) & np.isfinite(agl)
    closure = (
        float(np.median(agl[landing_window])) if landing_window.any() else float("nan")
    )

    # Did the pilot actually sit still while we calibrated? A log that was
    # started in the air calibrates against a point already hundreds of
    # metres up, and every AGL figure inherits that error.
    idx = np.flatnonzero(launch_window)
    moved = _displacement_m(fixes, idx[0], idx[-1])
    if not had_ground_time or moved > 80.0:
        warnings.append(
            "This log appears to start in the air rather than on the ground, "
            "so height above ground is calibrated against a point that was "
            "already flying and may be off by a long way."
        )
    elif np.isfinite(closure) and abs(closure) > 50.0:
        extra = (
            " This log has no usable GPS altitude, so terrain clearance "
            "falls back on pressure altitude and inherits its "
            "standard-atmosphere error."
            if channel == "pressure"
            else ""
        )
        warnings.append(
            f"Height above ground closes {closure:+.0f} m out at landing, "
            "which is more than this method should drift -- most likely the "
            "flight did not end on the ground, or ended somewhere the "
            f"elevation model has wrong. Treat terrain clearance on this "
            f"flight as approximate.{extra}"
        )

    if coverage < 0.99:
        warnings.append(
            f"Elevation data is missing under {(1 - coverage) * 100:.0f}% of "
            "this track; height above ground is blank there."
        )

    return TerrainProfile(
        ground_elev_m=ground,
        agl_m=agl,
        offset_m=offset,
        closure_error_m=closure,
        coverage=coverage,
        source=SRTM,
        altitude_channel=channel,
        warnings=warnings,
    )


def _displacement_m(fixes: FixSeries, start: int, stop: int) -> float:
    """Straight-line ground distance between two fixes, metres."""
    if start == stop:
        return 0.0
    return float(
        haversine(
            fixes.lat[start], fixes.lon[start], fixes.lat[stop], fixes.lon[stop]
        )
    )


@dataclass
class TerrainSummary:
    """The terrain figures worth putting in a report or a logbook row.

    Separate from TerrainProfile because that one holds per-fix arrays: this
    is the part that belongs in JSON and in a database column.
    """

    source: str
    altitude_channel: str
    coverage: float
    offset_m: float
    closure_error_m: float
    launch_elev_m: float
    landing_elev_m: float
    max_agl_m: float
    min_agl_m: float  # away from the landing area -- see summarise()
    median_agl_m: float
    agl_at_3min_m: float


def _rolling_median(values: np.ndarray, window: int) -> np.ndarray:
    """Median over a centred window of `window` samples, ignoring NaN and
    shrinking the window at the array edges (as series.smooth does)."""
    if window <= 1 or len(values) == 0:
        return values
    half = window // 2
    padded = np.concatenate(
        [np.full(half, np.nan), values, np.full(half, np.nan)]
    )
    frames = np.lib.stride_tricks.sliding_window_view(padded, 2 * half + 1)
    with warnings_suppressed():
        return np.nanmedian(frames, axis=1)


@contextmanager
def warnings_suppressed():
    """nanmedian warns on an all-NaN window; an all-NaN answer is the
    correct one here, so the warning is noise."""
    with np.errstate(invalid="ignore"):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            yield


def _nan_summary(profile: TerrainProfile) -> TerrainSummary:
    nan = float("nan")
    return TerrainSummary(
        source=profile.source,
        altitude_channel=profile.altitude_channel,
        coverage=profile.coverage,
        offset_m=profile.offset_m,
        closure_error_m=profile.closure_error_m,
        launch_elev_m=nan,
        landing_elev_m=nan,
        max_agl_m=nan,
        min_agl_m=nan,
        median_agl_m=nan,
        agl_at_3min_m=nan,
    )


def summarise(
    profile: TerrainProfile, fixes: FixSeries, config
) -> TerrainSummary:
    """Reduce an airborne terrain profile to scalars.

    Pass the airborne slice of both, so these describe the flight rather
    than the time spent standing at the hill.

    `min_agl_m` excludes both ends of the flight. At touchdown every flight
    reaches zero, and in the first seconds after launch the height is zero
    because that is the point the calibration is anchored to -- take the
    plain minimum and the answer is "about zero" for every flight ever
    flown. What a pilot actually wants is how close to the ground they came
    while flying, so the start is cut by time and the landing by distance.
    """
    n = len(fixes)
    if profile.source == NONE or n == 0:
        return _nan_summary(profile)

    agl = profile.agl_m
    known = np.isfinite(agl)
    if not known.any():
        return _nan_summary(profile)

    elapsed = (fixes.t_s - fixes.t_s[0]).astype(float)
    to_landing = haversine(fixes.lat, fixes.lon, fixes.lat[-1], fixes.lon[-1])
    away = (
        known
        & (elapsed > config.min_agl_exclude_after_launch_s)
        & (to_landing > config.near_landing_radius_m)
    )
    # Taken over a rolling median so a single bad elevation cell cannot
    # masquerade as the closest approach to the ground.
    dt = np.median(np.diff(fixes.t_s)) if n > 1 else 1.0
    window = int(max(1, round(config.min_agl_median_window_s / max(dt, 0.1))))
    smoothed = _rolling_median(agl, window | 1)  # odd, so it stays centred
    usable = away & np.isfinite(smoothed)
    # A flight too short to have a middle has nothing left to report.
    min_agl = float(np.min(smoothed[usable])) if usable.any() else float("nan")
    at_3min = float("nan")
    if elapsed[-1] >= 180.0:
        idx = int(np.argmin(np.abs(elapsed - 180.0)))
        at_3min = float(agl[idx])

    def first_known(values: np.ndarray, reverse: bool = False) -> float:
        order = np.flatnonzero(np.isfinite(values))
        if not len(order):
            return float("nan")
        return float(values[order[-1] if reverse else order[0]])

    return TerrainSummary(
        source=profile.source,
        altitude_channel=profile.altitude_channel,
        coverage=profile.coverage,
        offset_m=profile.offset_m,
        closure_error_m=profile.closure_error_m,
        launch_elev_m=first_known(profile.ground_elev_m),
        landing_elev_m=first_known(profile.ground_elev_m, reverse=True),
        max_agl_m=float(np.max(agl[known])),
        min_agl_m=min_agl,
        median_agl_m=float(np.median(agl[known])),
        agl_at_3min_m=at_3min,
    )

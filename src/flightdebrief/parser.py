"""IGC file parsing: headers, the I-record extension table, and B-record fixes.

The core B-record fields (time, lat/lon, validity, pressure and GNSS
altitude -- columns 1-35) are fixed by the IGC spec and identical across
loggers, so they stay fixed-offset slices. Everything past column 35 is
logger-declared and must be read from the file's I record. Both prototype
scripts hardcoded columns 38-40 (GSP) and 41-43 (HDT) because that happened
to match this one app's output; parse_i_record() replaces that assumption.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

# Minimum length to attempt a core decode: through GNSS altitude (col 35).
# A line with core fields but no extensions is still a usable fix -- both
# prototypes wrongly required 43 chars and silently dropped such lines.
MIN_B_RECORD_LEN = 35

# Extension codes this package understands. Anything else in the I record
# is parsed but ignored.
_EXT_FXA = "FXA"
_EXT_GSP = "GSP"
_EXT_HDT = "HDT"


@dataclass(frozen=True)
class IExtension:
    """One extension field declared by the I record.

    start_col / end_col are 0-indexed Python slice bounds (start inclusive,
    end exclusive), converted from the IGC spec's 1-indexed inclusive
    columns.
    """

    code: str
    start_col: int
    end_col: int


@dataclass
class Fix:
    """One decoded B-record.

    Built one-per-line during parsing, then stacked into a FixSeries. Kept
    as a per-row dataclass so the line decoder can be unit tested in
    isolation: feed it one line, get one typed object or None.
    """

    t_s: int  # seconds since UTC midnight, monotonic after rollover fixup
    lat: float
    lon: float
    pressure_alt_m: int
    gnss_alt_m: int
    valid: str  # 'A' = 3D fix, 'V' = 2D
    fxa_m: float | None = None
    gsp_kmh: float | None = None
    hdt_deg: float | None = None


@dataclass
class FixSeries:
    """Columnar (numpy) storage for a whole flight.

    Dataclass-of-arrays rather than a list of Fix objects: every downstream
    module does vectorized math over whole-flight arrays, and an
    array-of-dataclasses would need a conversion step in front of all of
    them.
    """

    t_s: np.ndarray
    lat: np.ndarray
    lon: np.ndarray
    pressure_alt_m: np.ndarray
    gnss_alt_m: np.ndarray
    gsp_kmh: np.ndarray  # NaN where the logger did not provide it
    hdt_deg: np.ndarray  # NaN where absent; kept for cross-check only

    def __len__(self) -> int:
        return len(self.t_s)

    @classmethod
    def from_fixes(cls, fixes: list[Fix]) -> "FixSeries":
        def col(attr: str, dtype=float) -> np.ndarray:
            vals = [getattr(f, attr) for f in fixes]
            if dtype is float:
                vals = [np.nan if v is None else v for v in vals]
            return np.asarray(vals, dtype=dtype)

        return cls(
            t_s=col("t_s", dtype=np.int64),
            lat=col("lat"),
            lon=col("lon"),
            pressure_alt_m=col("pressure_alt_m"),
            gnss_alt_m=col("gnss_alt_m"),
            gsp_kmh=col("gsp_kmh"),
            hdt_deg=col("hdt_deg"),
        )

    def slice(self, start: int, stop: int) -> "FixSeries":
        """Inclusive-start, inclusive-stop slice (the airborne window)."""
        s = slice(start, stop + 1)
        return FixSeries(
            t_s=self.t_s[s],
            lat=self.lat[s],
            lon=self.lon[s],
            pressure_alt_m=self.pressure_alt_m[s],
            gnss_alt_m=self.gnss_alt_m[s],
            gsp_kmh=self.gsp_kmh[s],
            hdt_deg=self.hdt_deg[s],
        )


@dataclass
class Flight:
    """A parsed IGC file: header metadata plus the full fix series."""

    fixes: FixSeries
    headers: dict[str, str]
    date: str | None  # ISO yyyy-mm-dd, or None if the file had no date header
    extensions: list[IExtension]
    n_lines_skipped: int
    source_path: str


def parse_i_record(line: str) -> list[IExtension]:
    """Parse an I record into its declared extension fields.

    Format: 'I' + 2-digit extension count + that many 7-char groups of
    2-digit start column, 2-digit end column (1-indexed inclusive), and a
    3-char field code. For example 'I033637FXA3840GSP4143HDT' declares three
    extensions: FXA at columns 36-37, GSP at 38-40, HDT at 41-43.

    Returns [] for a malformed or truncated I record rather than raising --
    a file whose extensions can't be read is still analyzable from its core
    fields, since GPS-derived speed and heading are preferred anyway.
    """
    line = line.strip()
    if len(line) < 3 or not line.startswith("I"):
        return []
    try:
        count = int(line[1:3])
    except ValueError:
        return []

    extensions: list[IExtension] = []
    for i in range(count):
        base = 3 + i * 7
        group = line[base : base + 7]
        if len(group) < 7:
            break  # truncated declaration; keep what parsed cleanly
        try:
            start_1idx = int(group[0:2])
            end_1idx = int(group[2:4])
        except ValueError:
            break
        code = group[4:7]
        if start_1idx < 1 or end_1idx < start_1idx:
            continue
        extensions.append(
            IExtension(code=code, start_col=start_1idx - 1, end_col=end_1idx)
        )
    return extensions


def _extension_value(line: str, ext: IExtension) -> float | None:
    """Slice one extension field out of a B record.

    Returns None rather than raising if the line is too short or the field
    isn't numeric: a logger that occasionally drops GSP shouldn't cost us
    the position and altitude recorded in that same second.
    """
    if len(line) < ext.end_col:
        return None
    raw = line[ext.start_col : ext.end_col].strip()
    if not raw:
        return None
    try:
        return float(int(raw))
    except ValueError:
        return None


def decode_b_record(line: str, extensions: list[IExtension]) -> Fix | None:
    """Decode one B record into a Fix, or None if the line is unusable.

    Core fields are read at their spec-fixed offsets. Extension fields are
    read at whatever columns the I record declared, best-effort.

    Latitude is DDMMmmm (degrees, minutes, thousandths of a minute);
    longitude is DDDMMmmm. Both are converted to signed decimal degrees.
    """
    if not line.startswith("B") or len(line) < MIN_B_RECORD_LEN:
        return None
    try:
        t_s = int(line[1:3]) * 3600 + int(line[3:5]) * 60 + int(line[5:7])
        lat = int(line[7:9]) + int(line[9:14]) / 1000.0 / 60.0
        if line[14] == "S":
            lat = -lat
        lon = int(line[15:18]) + int(line[18:23]) / 1000.0 / 60.0
        if line[23] == "W":
            lon = -lon
        valid = line[24]
        pressure_alt_m = int(line[25:30])
        gnss_alt_m = int(line[30:35])
    except ValueError:
        return None

    fix = Fix(
        t_s=t_s,
        lat=lat,
        lon=lon,
        pressure_alt_m=pressure_alt_m,
        gnss_alt_m=gnss_alt_m,
        valid=valid,
    )
    for ext in extensions:
        value = _extension_value(line, ext)
        if value is None:
            continue
        if ext.code == _EXT_FXA:
            fix.fxa_m = value
        elif ext.code == _EXT_GSP:
            fix.gsp_kmh = value
        elif ext.code == _EXT_HDT:
            fix.hdt_deg = value
    return fix


def _parse_date_header(line: str) -> str | None:
    """Extract an ISO date from HFDTEDATE:DDMMYY,NN or bare HFDTEDDMMYY."""
    raw = None
    if line.startswith("HFDTEDATE:"):
        raw = line.split(":", 1)[1].split(",")[0].strip()
    elif line.startswith("HFDTE") and len(line) >= 11:
        candidate = line[5:11]
        if candidate.isdigit():
            raw = candidate
    if not raw or len(raw) != 6 or not raw.isdigit():
        return None
    dd, mo, yy = raw[0:2], raw[2:4], raw[4:6]
    return f"20{yy}-{mo}-{dd}"


def _fix_midnight_rollover(fixes: list[Fix]) -> None:
    """Add 86400 s whenever the clock jumps backwards, so t_s stays
    monotonic across a UTC midnight crossing. Mutates in place.
    """
    offset = 0
    for i in range(1, len(fixes)):
        if fixes[i].t_s + offset < fixes[i - 1].t_s - 60:
            offset += 86400
        fixes[i].t_s += offset


def parse_igc(path: str | Path) -> Flight:
    """Parse an IGC file into a Flight.

    Malformed B records are counted and skipped rather than aborting the
    parse. Raises ValueError only if the file yields too few usable fixes to
    analyze.
    """
    path = Path(path)
    headers: dict[str, str] = {}
    date: str | None = None
    extensions: list[IExtension] = []
    raw_b_lines: list[str] = []
    n_skipped = 0

    with path.open(errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\r\n")
            if not line:
                continue
            kind = line[0]
            if kind == "B":
                raw_b_lines.append(line)
            elif kind == "I" and not extensions:
                extensions = parse_i_record(line)
            elif kind == "H":
                if date is None:
                    date = _parse_date_header(line)
                if ":" in line:
                    key, value = line.split(":", 1)
                    headers[key] = value.strip()

    fixes: list[Fix] = []
    for line in raw_b_lines:
        fix = decode_b_record(line, extensions)
        if fix is None:
            n_skipped += 1
        else:
            fixes.append(fix)

    if len(fixes) < 10:
        raise ValueError(
            f"{path.name}: only {len(fixes)} usable B records "
            f"({n_skipped} skipped) -- too few to analyze"
        )

    _fix_midnight_rollover(fixes)

    return Flight(
        fixes=FixSeries.from_fixes(fixes),
        headers=headers,
        date=date,
        extensions=extensions,
        n_lines_skipped=n_skipped,
        source_path=str(path),
    )


def glider_type(headers: dict[str, str]) -> str | None:
    return headers.get("HFGTYGLIDERTYPE")


def recorder_type(headers: dict[str, str]) -> str | None:
    return headers.get("HFFTYFRTYPE")


def has_real_barometer(fixes: FixSeries) -> bool:
    """True if pressure altitude looks like an independent sensor rather
    than a mirror of GPS altitude.

    The Spec flags this: a phone without a barometer makes the pressure
    field echo GNSS altitude, which collapses vario quality. Detect it so
    the report can warn instead of printing confident-looking numbers.
    """
    pa, ga = fixes.pressure_alt_m, fixes.gnss_alt_m
    if np.allclose(pa, ga, atol=1.0):
        return False
    return float(np.std(pa)) > 1.0

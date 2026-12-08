"""B-record decoding, file-level parsing, and the failure modes that matter.

A phone flight recorder writes imperfect files: dropped fields, truncated
lines, occasional 2-3 second gaps. The parser must lose the bad line, never
the flight.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from flightdebrief.parser import (
    MIN_B_RECORD_LEN,
    decode_b_record,
    has_real_barometer,
    parse_i_record,
    parse_igc,
)

GAGGLE_EXTENSIONS = parse_i_record("I033637FXA3840GSP4143HDT")
VALID_LINE = "B0625372815565N08356041EA015630164615032271"


def test_decodes_every_core_field():
    fix = decode_b_record(VALID_LINE, GAGGLE_EXTENSIONS)
    assert fix is not None
    assert fix.t_s == 6 * 3600 + 25 * 60 + 37
    # 28 degrees 15.565 minutes north
    assert fix.lat == pytest.approx(28 + 15.565 / 60)
    # 083 degrees 56.041 minutes east
    assert fix.lon == pytest.approx(83 + 56.041 / 60)
    assert fix.valid == "A"
    assert fix.pressure_alt_m == 1563
    assert fix.gnss_alt_m == 1646
    assert fix.fxa_m == 15
    assert fix.gsp_kmh == 32
    assert fix.hdt_deg == 271


def test_southern_and_western_hemispheres_are_negated():
    south_west = "B0625372815565S08356041WA015630164615032271"
    fix = decode_b_record(south_west, GAGGLE_EXTENSIONS)
    assert fix is not None
    assert fix.lat < 0
    assert fix.lon < 0


@pytest.mark.parametrize(
    "line,reason",
    [
        ("H0625372815565N08356041EA015630164615032271", "not a B record"),
        ("B0625372815565N08356", "truncated mid-record"),
        ("B" + "0" * (MIN_B_RECORD_LEN - 2), "one char short of the core minimum"),
        ("B062537281XX65N08356041EA015630164615032271", "non-digit latitude"),
        ("B0625372815565N08356041EA0156X0164615032271", "non-digit altitude"),
        ("B", "just the record type"),
        ("", "empty line"),
    ],
)
def test_unusable_lines_return_none_without_raising(line, reason):
    assert decode_b_record(line, GAGGLE_EXTENSIONS) is None, reason


def test_core_fields_survive_a_line_with_no_extensions():
    """Both prototypes required 43 characters and silently dropped these."""
    core_only = VALID_LINE[:MIN_B_RECORD_LEN]
    fix = decode_b_record(core_only, GAGGLE_EXTENSIONS)
    assert fix is not None
    assert fix.pressure_alt_m == 1563
    assert fix.gnss_alt_m == 1646
    assert fix.gsp_kmh is None
    assert fix.hdt_deg is None


def test_one_unreadable_extension_does_not_discard_the_whole_fix():
    """A logger that occasionally drops GSP shouldn't cost us the altitude
    and position recorded in that same second."""
    blanked = VALID_LINE[:37] + "   " + VALID_LINE[40:]
    fix = decode_b_record(blanked, GAGGLE_EXTENSIONS)
    assert fix is not None
    assert fix.gsp_kmh is None
    assert fix.hdt_deg == 271
    assert fix.pressure_alt_m == 1563


def test_no_extensions_declared_means_core_only():
    fix = decode_b_record(VALID_LINE, [])
    assert fix is not None
    assert fix.pressure_alt_m == 1563
    assert fix.fxa_m is None
    assert fix.gsp_kmh is None
    assert fix.hdt_deg is None


# --- file-level parsing -------------------------------------------------


def test_parses_a_real_flight(sample_flight):
    flight = parse_igc(sample_flight)
    assert len(flight.fixes) == 803
    assert flight.n_lines_skipped == 0
    assert flight.date == "2026-11-11"
    assert flight.headers["HFGTYGLIDERTYPE"] == "Ozone/Geo 6"
    assert [e.code for e in flight.extensions] == ["FXA", "GSP", "HDT"]


def test_timestamps_are_monotonic_across_midnight(synthetic):
    """A flight crossing 00:00 UTC must not have its clock run backwards."""
    flight = parse_igc(synthetic / "midnight_rollover.igc")
    t = flight.fixes.t_s
    assert np.all(np.diff(t) > 0), "timestamps went backwards at midnight"
    # 23:59:57 is 86397 s; the four fixes after it must keep counting up.
    assert t[0] == 86397
    assert t[3] == 86400
    assert t[4] == 86401


def test_malformed_lines_are_skipped_not_fatal(synthetic):
    """The fixture interleaves exactly 4 unusable lines among 40 good ones."""
    flight = parse_igc(synthetic / "malformed_b_lines.igc")
    assert flight.n_lines_skipped == 4
    assert len(flight.fixes) == 40
    assert np.all(np.isfinite(flight.fixes.pressure_alt_m))


def test_missing_i_record_degrades_to_core_fields(synthetic):
    """Position and altitude still parse; the untrusted extension fields
    simply become NaN, which is the preferred data path anyway."""
    flight = parse_igc(synthetic / "no_i_record.igc")
    assert flight.extensions == []
    assert len(flight.fixes) == 60
    assert np.all(np.isfinite(flight.fixes.pressure_alt_m))
    assert np.all(np.isnan(flight.fixes.gsp_kmh))
    assert np.all(np.isnan(flight.fixes.hdt_deg))


def test_blank_extension_columns_become_nan(synthetic):
    flight = parse_igc(synthetic / "blank_extensions.igc")
    assert len(flight.fixes) == 60
    assert np.all(np.isnan(flight.fixes.gsp_kmh))
    assert np.all(np.isfinite(flight.fixes.pressure_alt_m))


def test_too_few_fixes_raises(synthetic):
    with pytest.raises(ValueError, match="too few"):
        parse_igc(synthetic / "short_file.igc")


def test_barometer_detection(sample_flight, synthetic):
    """A phone with no barometer mirrors GPS altitude into the pressure
    field, which collapses vario quality -- detect it so the report can warn
    rather than printing confident numbers."""
    assert has_real_barometer(parse_igc(sample_flight).fixes) is True
    assert has_real_barometer(parse_igc(synthetic / "no_barometer.igc").fixes) is False


def test_fix_series_slice_is_inclusive(sample_flight):
    flight = parse_igc(sample_flight)
    sliced = flight.fixes.slice(10, 20)
    assert len(sliced) == 11
    assert sliced.t_s[0] == flight.fixes.t_s[10]
    assert sliced.t_s[-1] == flight.fixes.t_s[20]


def test_real_logs_have_irregular_fix_intervals(sample_flight):
    """The analysis must divide by actual dt, never an assumed 1 Hz cadence.
    This asserts the premise: these files really do have gaps."""
    flight = parse_igc(sample_flight)
    gaps = np.diff(flight.fixes.t_s)
    assert np.any(gaps > 1), "expected irregular sampling in this log"

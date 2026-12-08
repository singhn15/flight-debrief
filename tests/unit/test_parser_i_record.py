"""I-record parsing must be driven by the file, not by hardcoded columns.

Both prototype scripts read GSP at columns 38-40 and HDT at 41-43 because
that matched this one logger. These tests pin the generic behaviour: the
same code must follow a different declaration to different columns.
"""
from __future__ import annotations

from flightdebrief.parser import IExtension, parse_i_record


def test_parses_the_real_gaggle_i_record():
    """The declaration in every file under raw-igc/."""
    extensions = parse_i_record("I033637FXA3840GSP4143HDT")
    assert extensions == [
        # 1-indexed inclusive 36-37 becomes the 0-indexed slice [35:37]
        IExtension(code="FXA", start_col=35, end_col=37),
        IExtension(code="GSP", start_col=37, end_col=40),
        IExtension(code="HDT", start_col=40, end_col=43),
    ]


def test_follows_a_different_declaration_to_different_columns():
    """A hypothetical logger that writes the same codes elsewhere, in a
    different order. A hardcoded parser would get this wrong."""
    extensions = parse_i_record("I024043HDT3639GSP")
    assert extensions == [
        IExtension(code="HDT", start_col=39, end_col=43),
        IExtension(code="GSP", start_col=35, end_col=39),
    ]


def test_unknown_extension_codes_are_parsed_but_harmless():
    extensions = parse_i_record("I023638ENL3941TAS")
    assert [e.code for e in extensions] == ["ENL", "TAS"]


def test_respects_the_declared_count_and_ignores_trailing_junk():
    extensions = parse_i_record("I013637FXA3840GSP")
    assert [e.code for e in extensions] == ["FXA"]


def test_truncated_declaration_keeps_what_parsed_cleanly():
    extensions = parse_i_record("I023637FXA38")
    assert [e.code for e in extensions] == ["FXA"]


def test_malformed_records_return_empty_rather_than_raising():
    assert parse_i_record("IXX3637FXA") == []
    assert parse_i_record("I") == []
    assert parse_i_record("") == []
    assert parse_i_record("B0625372815565N08356041EA") == []


def test_nonsensical_column_ranges_are_dropped():
    """End before start: skip that entry, keep the valid one."""
    extensions = parse_i_record("I024036FXA3840GSP")
    assert [e.code for e in extensions] == ["GSP"]


def test_slice_bounds_actually_index_the_right_substring():
    """The 0-indexed conversion is the part most likely to be off by one, so
    assert it against a real B record rather than only against numbers."""
    line = "B0625372815565N08356041EA015630164615032271"
    fxa, gsp, hdt = parse_i_record("I033637FXA3840GSP4143HDT")
    assert line[fxa.start_col : fxa.end_col] == "15"
    assert line[gsp.start_col : gsp.end_col] == "032"
    assert line[hdt.start_col : hdt.end_col] == "271"

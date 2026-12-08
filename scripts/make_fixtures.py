#!/usr/bin/env python3
"""Regenerate the synthetic IGC fixtures under tests/fixtures/synthetic/.

Each fixture is derived from a real log so the header block and B-record
shape stay authentic, then deliberately broken in one specific way. Run this
only when a fixture needs to change -- the generated files are committed.

    uv run python scripts/make_fixtures.py
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "raw-igc" / "nishant.20261111-121235.igc"
OUT = ROOT / "tests" / "fixtures" / "synthetic"


def read_source() -> tuple[list[str], list[str]]:
    """Split the source log into its header lines and its B records."""
    lines = SOURCE.read_text(errors="replace").splitlines()
    headers = [ln for ln in lines if not ln.startswith("B")]
    b_records = [ln for ln in lines if ln.startswith("B")]
    return headers, b_records


def write(name: str, lines: list[str]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text("\r\n".join(lines) + "\r\n")
    print(f"wrote {name} ({len(lines)} lines)")


def main() -> None:
    headers, b_records = read_source()

    # Too few fixes to analyze: parse_igc should raise.
    write("short_file.igc", headers + b_records[:5])

    # No I record: core fields must still decode, extensions become None.
    write(
        "no_i_record.igc",
        [ln for ln in headers if not ln.startswith("I")] + b_records[:60],
    )

    # Midnight rollover: rewrite timestamps to straddle 00:00:00 UTC.
    rollover = []
    times = ["235957", "235958", "235959", "000000", "000001", "000002"]
    for i, b in enumerate(b_records[:60]):
        stamp = times[i] if i < len(times) else "0000%02d" % (i - len(times) + 3)
        rollover.append("B" + stamp + b[7:])
    write("midnight_rollover.igc", headers + rollover)

    # Malformed lines interleaved with valid ones. Exactly 4 bad lines, all
    # of which the parser must skip without raising.
    good = b_records[:40]
    malformed = [
        good[0][:20],  # truncated mid-longitude
        good[1][:34],  # one char short of the 35-char core minimum
        "B062537281XX65N08356041EA015630164615000000",  # non-digit latitude
        "B",  # just the record type
    ]
    mixed: list[str] = []
    for i, line in enumerate(good):
        mixed.append(line)
        if i < len(malformed):
            mixed.append(malformed[i])
    write("malformed_b_lines.igc", headers + mixed)

    # Valid core records whose GSP/HDT extension columns are blank: those
    # fields must come back None without the fix being discarded.
    blank_ext = [line[:37] + "   " + "   " for line in b_records[:60]]
    write("blank_extensions.igc", headers + blank_ext)

    # No barometer: pressure altitude mirrors GNSS altitude exactly, which
    # should trigger the has_real_barometer() warning.
    no_baro = [line[:25] + line[30:35] + line[30:] for line in b_records[:60]]
    write("no_barometer.igc", headers + no_baro)


if __name__ == "__main__":
    main()

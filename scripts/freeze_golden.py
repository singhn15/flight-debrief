#!/usr/bin/env python3
"""Freeze the golden regression snapshots under tests/golden/data/.

The golden suite compares a REFERENCE SET of real flights -- the ones that
have a snapshot here -- against their frozen output. This script maintains
that set. It works from the snapshots that already exist, so a new log
dropped into raw-igc/ is ignored (and listed at the end) until you promote it
on purpose with --add.

Re-freezing is a deliberate, reviewed action -- not an automatic "update
snapshot" button. There is no flag to overwrite silently: the script prints
a diff summary against the existing goldens and requires --write to commit
the change, so a metric definition can never drift without someone seeing
the numbers move.

    uv run python scripts/freeze_golden.py                    # show what would change
    uv run python scripts/freeze_golden.py --write            # re-freeze the reference set
    uv run python scripts/freeze_golden.py --add 20261211-124959          # preview promoting a flight
    uv run python scripts/freeze_golden.py --add 20261211-124959 --write  # actually add it

Run `flightdebrief import` first when promoting a flight from a new region:
analysis is cache-only, so a missing elevation tile would freeze that flight
with terrain unavailable.

Promote a flight when it exercises something the set does not: another
recorder, a log with no barometer, a new site, a failure mode. Not for every
flight -- each snapshot commits that flight's lift-encounter coordinates to
the repository, and the property and consistency tests already run over all
of them without needing one.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from flightdebrief.analysis import analyze
from flightdebrief.config import Config
from flightdebrief.report import to_dict

ROOT = Path(__file__).resolve().parent.parent
RAW_IGC = ROOT / "raw-igc"
GOLDEN = ROOT / "tests" / "golden" / "data"

# Keys whose value is a long list; the diff summary reports their length
# rather than dumping every entry.
_LIST_KEYS = {
    "lift", "turns", "thermals", "per_minute", "circle_drifts", "circle_fits",
}


def flatten(obj, prefix: str = "") -> dict[str, object]:
    """Flatten nested dicts to dotted paths, summarizing long lists."""
    flat: dict[str, object] = {}
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{prefix}.{key}" if prefix else key
            if key in _LIST_KEYS and isinstance(value, list):
                flat[f"{path}[len]"] = len(value)
            else:
                flat.update(flatten(value, path))
    elif isinstance(obj, list):
        flat[f"{prefix}[len]"] = len(obj)
    else:
        flat[prefix] = obj
    return flat


def diff_summary(old: dict, new: dict) -> list[str]:
    """Human-readable list of what moved between two snapshots."""
    old_flat, new_flat = flatten(old), flatten(new)
    lines: list[str] = []
    for key in sorted(set(old_flat) | set(new_flat)):
        before, after = old_flat.get(key, "<absent>"), new_flat.get(key, "<absent>")
        if before == after:
            continue
        if isinstance(before, float) and isinstance(after, float):
            if abs(before - after) < 1e-6:
                continue
        lines.append(f"    {key}: {before} -> {after}")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write",
        action="store_true",
        help="write the new snapshots (otherwise only report what would change)",
    )
    parser.add_argument(
        "--add",
        nargs="+",
        metavar="FLIGHT",
        default=[],
        help="promote flights into the reference set, by date-time "
        "(20261211-124959) or filename",
    )
    args = parser.parse_args()

    GOLDEN.mkdir(parents=True, exist_ok=True)
    all_logs = sorted(RAW_IGC.glob("*.igc"))
    if not all_logs:
        print(f"no IGC files found in {RAW_IGC}")
        return 1

    # The reference set is whatever already has a snapshot, plus anything
    # being promoted this run.
    problems = 0
    members = {snapshot.stem for snapshot in GOLDEN.glob("*.json")}
    for name in args.add:
        matches = [
            log for log in all_logs
            if log.stem == Path(name).stem or log.stem.endswith(Path(name).stem)
        ]
        if len(matches) != 1:
            print(f"error: --add {name!r} matches {len(matches)} logs in {RAW_IGC}")
            return 1
        members.add(matches[0].stem)

    by_stem = {log.stem: log for log in all_logs}
    flights = []
    for stem in sorted(members):
        if stem in by_stem:
            flights.append(by_stem[stem])
        else:
            print(f"MISSING  {stem}.json has no log in {RAW_IGC}")
            problems += 1

    changed = 0
    for path in flights:
        payload = to_dict(analyze(path, Config()))
        target = GOLDEN / f"{path.stem}.json"
        rendered = json.dumps(payload, indent=2, sort_keys=True) + "\n"

        if not target.exists():
            print(f"NEW      {target.name}")
            changed += 1
        else:
            existing = json.loads(target.read_text())
            lines = diff_summary(existing, payload)
            if lines:
                print(f"CHANGED  {target.name}  ({len(lines)} field(s))")
                for line in lines[:40]:
                    print(line)
                if len(lines) > 40:
                    print(f"    ... and {len(lines) - 40} more")
                changed += 1
            else:
                print(f"same     {target.name}")
                continue

        if args.write:
            target.write_text(rendered)

    outside = [log for log in all_logs if log.stem not in members]
    if outside:
        print(
            f"\n{len(outside)} log(s) are not in the reference set (no snapshot, "
            "and none is needed for the suite to pass):"
        )
        for log in outside:
            print(f"  {log.name}")
        print("promote one on purpose with:  --add <date-time>")

    if changed and not args.write:
        print(
            f"\n{changed} snapshot(s) would change. "
            "Review the numbers above, then re-run with --write."
        )
        return 1
    if changed:
        print(f"\nwrote {changed} snapshot(s).")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())

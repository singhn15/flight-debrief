#!/usr/bin/env python3
"""Freeze the golden regression snapshots under tests/golden/data/.

Re-freezing is a deliberate, reviewed action -- not an automatic "update
snapshot" button. There is no flag to overwrite silently: the script prints
a diff summary against the existing goldens and requires --write to commit
the change, so a metric definition can never drift without someone seeing
the numbers move.

    uv run python scripts/freeze_golden.py           # show what would change
    uv run python scripts/freeze_golden.py --write   # actually re-freeze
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
    args = parser.parse_args()

    GOLDEN.mkdir(parents=True, exist_ok=True)
    flights = sorted(RAW_IGC.glob("*.igc"))
    if not flights:
        print(f"no IGC files found in {RAW_IGC}")
        return 1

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

    if changed and not args.write:
        print(
            f"\n{changed} snapshot(s) would change. "
            "Review the numbers above, then re-run with --write."
        )
        return 1
    if changed:
        print(f"\nwrote {changed} snapshot(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

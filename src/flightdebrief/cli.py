"""Command-line entry point: `flightdebrief analyze <path.igc>`."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .analysis import analyze
from .config import Config
from .report import render_text, to_dict


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flightdebrief",
        description="Analyze a paragliding IGC flight log.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze_cmd = subparsers.add_parser(
        "analyze", help="Analyze one IGC file and report on it."
    )
    analyze_cmd.add_argument("path", type=Path, help="Path to the .igc file")
    analyze_cmd.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON instead of the text report",
    )
    analyze_cmd.add_argument(
        "--config",
        type=Path,
        default=None,
        metavar="PATH",
        help="TOML file overriding any threshold in the default config",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        config = Config.from_toml(args.config) if args.config else Config()
        analysis = analyze(args.path, config)
    except (OSError, ValueError) as exc:
        # In JSON mode, keep the output machine-readable even on failure, so
        # a scripted caller doesn't have to parse stderr.
        if args.as_json:
            json.dump({"file": str(args.path), "error": str(exc)}, sys.stdout, indent=2)
            print()
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        json.dump(to_dict(analysis), sys.stdout, indent=2)
        print()
    else:
        print(render_text(analysis))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

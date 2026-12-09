"""Command-line entry point.

    flightdebrief serve                  run the web app
    flightdebrief import <path|dir>      analyse flights and store them

Everything else lives in the web app. The CLI used to carry text versions
of the flight report, the logbook, the trends and the lift map, which meant
two renderers for every view and two places a number could be formatted
differently. The web app is the one interface now; `import` stays because
it is how a logbook gets bootstrapped before a browser is open, and because
it is the piece worth scripting.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import store
from .config import Config


def _add_db_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        metavar="PATH",
        help="SQLite database path (default: $FLIGHTDEBRIEF_DB or ./flights.db)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flightdebrief",
        description="Analyse paragliding IGC flight logs.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    serve_cmd = subparsers.add_parser("serve", help="Run the web app.")
    serve_cmd.add_argument("--host", default="127.0.0.1", help="default: 127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8000, help="default: 8000")
    serve_cmd.add_argument(
        "--reload", action="store_true", help="auto-reload on code changes"
    )
    _add_db_flag(serve_cmd)

    import_cmd = subparsers.add_parser(
        "import",
        help="Analyse an IGC file or directory and store the results.",
    )
    import_cmd.add_argument(
        "path", type=Path, help="An .igc file, or a directory of them"
    )
    import_cmd.add_argument(
        "--config",
        type=Path,
        default=None,
        metavar="PATH",
        help="TOML file overriding any threshold in the default config",
    )
    import_cmd.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit the result as JSON instead of text",
    )
    _add_db_flag(import_cmd)

    return parser


def cmd_import(args) -> int:
    config = Config.from_toml(args.config) if args.config else Config()
    conn = store.connect(args.db)
    path = args.path

    if path.is_dir():
        results, failures = store.import_directory(path, conn, config)
    else:
        results, failures = [store.import_flight(path, conn, config)], []

    if args.as_json:
        json.dump(
            {
                "imported": [
                    {"id": r.flight_id, "file": r.source_file, "created": r.created}
                    for r in results
                ],
                "failed": [{"file": name, "error": error} for name, error in failures],
            },
            sys.stdout,
            indent=2,
        )
        print()
        return 1 if failures and not results else 0

    for result in results:
        verb = "imported" if result.created else "updated "
        print(f"  {verb}  #{result.flight_id:<4} {result.source_file}")
    for name, error in failures:
        print(f"  skipped   {name}: {error}", file=sys.stderr)

    where = args.db or store.db_path()
    print(f"\n{len(results)} flight(s) stored in {where}")
    if results:
        print("Open the web app to read them:  uv run flightdebrief serve")
    return 1 if failures and not results else 0


def cmd_serve(args) -> int:
    try:
        import uvicorn
    except ImportError:
        print(
            "error: the web app needs the 'web' extra. Install it with:\n"
            "  uv sync --extra web",
            file=sys.stderr,
        )
        return 1

    if args.db:
        import os

        os.environ["FLIGHTDEBRIEF_DB"] = str(args.db)

    print(f"flight-debrief running at http://{args.host}:{args.port}")
    print("Press Ctrl+C to stop.")
    uvicorn.run(
        "flightdebrief.web.api:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


COMMANDS = {
    "serve": cmd_serve,
    "import": cmd_import,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except (OSError, ValueError) as exc:
        if getattr(args, "as_json", False):
            json.dump({"error": str(exc)}, sys.stdout, indent=2)
            print()
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

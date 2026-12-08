"""Command-line entry point.

    flightdebrief analyze <path.igc>     one-off analysis, no database
    flightdebrief import <path|dir>      analyse and store
    flightdebrief list                   stored flights
    flightdebrief trends                 metrics across stored flights
    flightdebrief serve                  the web app
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import store
from .analysis import analyze
from .config import Config
from .report import render_text, to_dict


def _add_config_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        metavar="PATH",
        help="TOML file overriding any threshold in the default config",
    )


def _add_json_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON instead of human-readable text",
    )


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

    analyze_cmd = subparsers.add_parser(
        "analyze", help="Analyse one IGC file and report on it (no database)."
    )
    analyze_cmd.add_argument("path", type=Path, help="Path to the .igc file")
    _add_json_flag(analyze_cmd)
    _add_config_flag(analyze_cmd)

    import_cmd = subparsers.add_parser(
        "import", help="Analyse an IGC file or directory and store the results."
    )
    import_cmd.add_argument(
        "path", type=Path, help="An .igc file, or a directory of them"
    )
    _add_db_flag(import_cmd)
    _add_config_flag(import_cmd)

    list_cmd = subparsers.add_parser("list", help="List stored flights.")
    _add_db_flag(list_cmd)
    _add_json_flag(list_cmd)

    trends_cmd = subparsers.add_parser(
        "trends", help="Show metrics across stored flights, oldest first."
    )
    _add_db_flag(trends_cmd)
    _add_json_flag(trends_cmd)

    serve_cmd = subparsers.add_parser("serve", help="Run the web app.")
    serve_cmd.add_argument("--host", default="127.0.0.1", help="default: 127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8000, help="default: 8000")
    serve_cmd.add_argument(
        "--reload", action="store_true", help="auto-reload on code changes"
    )
    _add_db_flag(serve_cmd)

    return parser


def _load_config(args) -> Config:
    return Config.from_toml(args.config) if getattr(args, "config", None) else Config()


def cmd_analyze(args) -> int:
    config = _load_config(args)
    analysis = analyze(args.path, config)
    if args.as_json:
        json.dump(to_dict(analysis), sys.stdout, indent=2)
        print()
    else:
        print(render_text(analysis))
    return 0


def cmd_import(args) -> int:
    config = _load_config(args)
    conn = store.connect(args.db)
    path = args.path

    if path.is_dir():
        results, failures = store.import_directory(path, conn, config)
        for result in results:
            verb = "imported" if result.created else "updated "
            print(f"  {verb}  #{result.flight_id:<4} {result.source_file}")
        for name, error in failures:
            print(f"  skipped   {name}: {error}", file=sys.stderr)
        print(f"\n{len(results)} flight(s) stored in {store.db_path() if not args.db else args.db}")
        return 1 if failures and not results else 0

    result = store.import_flight(path, conn, config)
    verb = "imported" if result.created else "updated"
    print(f"{verb} #{result.flight_id} {result.source_file}")
    return 0


def cmd_list(args) -> int:
    conn = store.connect(args.db)
    flights = store.list_flights(conn)

    if args.as_json:
        json.dump(flights, sys.stdout, indent=2)
        print()
        return 0

    if not flights:
        print("no flights stored yet -- run: flightdebrief import raw-igc/")
        return 0

    print(
        f"{'id':>3}  {'date':10}  {'local':5}  {'airtime':>7}  {'max↑':>5}"
        f"  {'climb':>6}  {'L/D':>4}  {'turns+':>6}  {'lift↻':>6}"
    )
    for f in flights:
        def num(key: str, spec: str, scale: float = 1.0) -> str:
            value = f.get(key)
            return spec % (value * scale) if value is not None else "–"

        print(
            f"{f['id']:>3}  {f['flight_date'] or '?':10}"
            f"  {(f['launch_time_local'] or '')[:5]:5}"
            f"  {num('airtime_s', '%5.1fm', 1 / 60):>7}"
            f"  {num('max_alt_above_launch_m', '%4.0fm'):>5}"
            f"  {num('total_climb_m', '%5.0fm'):>6}"
            f"  {num('achieved_glide_ratio', '%4.1f'):>4}"
            f"  {num('share_of_turns_gaining', '%5.0f%%', 100):>6}"
            f"  {num('conversion_rate', '%5.0f%%', 100):>6}"
        )
    print(
        f"\n{len(flights)} flight(s).  turns+ = share of turns that gained height."
        "  lift↻ = share of lift encounters converted to climb."
    )
    return 0


def cmd_trends(args) -> int:
    conn = store.connect(args.db)
    payload = store.trends(conn)

    if args.as_json:
        json.dump(payload, sys.stdout, indent=2)
        print()
        return 0

    flights = payload["flights"]
    if not flights:
        print("no flights stored yet -- run: flightdebrief import raw-igc/")
        return 0

    print(f"TRENDS across {len(flights)} flight(s), oldest first")
    print(f"  {'':32} {' '.join((f['flight_date'] or '?')[5:] for f in flights)}")
    print()
    for key, meta in payload["metrics"].items():
        values = [f.get(key) for f in flights]
        present = [v for v in values if v is not None]
        if not present:
            continue

        unit = meta["unit"]
        scale = {"min": 1 / 60, "%": 100, "km": 1 / 1000}.get(unit, 1.0)
        scaled = [v * scale if v is not None else None for v in values]
        shown = [v for v in scaled if v is not None]
        whole = all(float(v).is_integer() for v in shown)
        spec = "%6.0f" if whole or max(abs(v) for v in shown) >= 20 else "%6.2f"

        rendered = " ".join(
            (spec % v) if v is not None else "     –" for v in scaled
        )
        label = f"{meta['label']}{f' ({unit})' if unit else ''}"
        print(f"  {label:<32}{rendered}   {_trend_direction(shown, meta['better'])}")

    print(
        "\n  A direction is shown only where the change across flights is larger"
        f"\n  than the scatter between them. With {len(flights)} flights, most of"
        " what you see\n  here is the weather rather than the flying."
    )
    return 0


def _trend_direction(values: list[float], better: str) -> str:
    """Describe a trend only when it stands out from the noise.

    A least-squares slope across all flights, compared against the spread
    between them. On a handful of flights almost nothing clears that bar,
    and saying so is more useful than labelling every metric as improving
    or declining off two endpoints.
    """
    if len(values) < 3:
        return ""

    import numpy as np

    x = np.arange(len(values), dtype=float)
    y = np.asarray(values, dtype=float)
    slope = float(np.polyfit(x, y, 1)[0])
    total_change = slope * (len(values) - 1)
    scatter = float(np.std(y))

    if scatter == 0 or abs(total_change) < scatter:
        return "no clear trend"
    improving = (total_change > 0) == (better == "higher")
    arrow = "↑" if total_change > 0 else "↓"
    return f"{arrow} {'improving' if improving else 'declining'}"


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
    uvicorn.run(
        "flightdebrief.web.api:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


COMMANDS = {
    "analyze": cmd_analyze,
    "import": cmd_import,
    "list": cmd_list,
    "trends": cmd_trends,
    "serve": cmd_serve,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except (OSError, ValueError) as exc:
        # In JSON mode keep the output machine-readable even on failure, so a
        # scripted caller doesn't have to parse stderr.
        if getattr(args, "as_json", False):
            json.dump({"error": str(exc)}, sys.stdout, indent=2)
            print()
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

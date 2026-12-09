"""Command-line entry point.

    flightdebrief analyze <path.igc>     one-off analysis, no database
    flightdebrief import <path|dir>      analyse and store
    flightdebrief list                   stored flights
    flightdebrief trends                 metrics across stored flights
    flightdebrief heatmap                where lift has been found, pooled
    flightdebrief serve                  the web app
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import heatmap as heatmap_mod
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

    heat_cmd = subparsers.add_parser(
        "heatmap",
        help="Pool lift across every stored flight onto a grid over the site.",
    )
    heat_cmd.add_argument(
        "--cell",
        type=float,
        default=heatmap_mod.DEFAULT_CELL_M,
        metavar="METRES",
        help=f"grid cell size (default: {heatmap_mod.DEFAULT_CELL_M:.0f})",
    )
    heat_cmd.add_argument(
        "--min-flights",
        type=int,
        default=heatmap_mod.DEFAULT_MIN_FLIGHTS,
        metavar="N",
        help=(
            "how many separate flights must have visited a cell before it "
            f"counts (default: {heatmap_mod.DEFAULT_MIN_FLIGHTS})"
        ),
    )
    heat_cmd.add_argument(
        "--top", type=int, default=12, metavar="N", help="rows to print (default: 12)"
    )
    _add_db_flag(heat_cmd)
    _add_json_flag(heat_cmd)
    _add_config_flag(heat_cmd)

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
        spec = f"%6.{meta.get('digits', 1)}f"

        rendered = " ".join(
            (spec % v) if v is not None else "     –" for v in scaled
        )
        label = f"{meta['label']}{f' ({unit})' if unit else ''}"
        print(f"  {label:<32}{rendered}   {_trend_direction(shown, meta['better'])}")

    print(
        "\n  A direction is shown only where the slope is larger than its own"
        "\n  uncertainty (a t-test at 95%). Most of what varies between flights"
        "\n  is the weather, so most metrics will read as no clear trend."
    )
    return 0


# Two-sided 95% critical values of Student's t, by degrees of freedom.
# The small-sample end is the part that matters: three monthly averages
# leave one degree of freedom and a bar of t = 12.7, which almost nothing
# clears. That is correct -- three points cannot establish a trend, however
# neatly they line up.
_T_CRITICAL = {
    1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36,
    8: 2.31, 9: 2.26, 10: 2.23, 12: 2.18, 15: 2.13, 20: 2.09, 25: 2.06,
    30: 2.04, 40: 2.02, 60: 2.00,
}


def _critical_t(df: int) -> float:
    if df in _T_CRITICAL:
        return _T_CRITICAL[df]
    larger = [k for k in sorted(_T_CRITICAL) if k > df]
    return _T_CRITICAL[larger[0]] if larger else 1.96


def _trend_direction(values: list[float], better: str) -> str:
    """Describe a trend only when the slope is distinguishable from noise.

    Compares the least-squares slope against its own standard error -- a
    t-test -- rather than against the spread of the values. Comparing
    against the spread is too easy to clear when there are few points: on
    three monthly averages almost any data reads as "improving", which is
    exactly the flattering nonsense this tool should not produce.
    """
    import numpy as np

    n = len(values)
    if n < 3:
        return "too few points"

    x = np.arange(n, dtype=float)
    y = np.asarray(values, dtype=float)
    sxx = float(np.sum((x - x.mean()) ** 2))
    if sxx == 0:
        return "no clear trend"

    slope = float(np.sum((x - x.mean()) * (y - y.mean())) / sxx)
    residuals = y - (y.mean() + slope * (x - x.mean()))
    sse = float(np.sum(residuals**2))

    if sse == 0:
        # A perfect fit: as certain as the data allows, and no division by
        # zero to do.
        significant = slope != 0
    else:
        t = slope / float(np.sqrt(sse / (n - 2) / sxx))
        significant = abs(t) >= _critical_t(n - 2)

    if not significant:
        return "not enough flights yet" if n < 6 else "no clear trend"

    improving = (slope > 0) == (better == "higher")
    arrow = "↑" if slope > 0 else "↓"
    return f"{arrow} {'improving' if improving else 'declining'}"


def cmd_heatmap(args) -> int:
    conn = store.connect(args.db)
    result = heatmap_mod.compute_heatmap(
        conn, _load_config(args), cell_m=args.cell, min_flights=args.min_flights
    )

    if args.as_json:
        from dataclasses import asdict

        payload = asdict(result)
        payload["bounds"] = result.bounds
        json.dump(payload, sys.stdout, indent=2)
        print()
        return 0

    if not result.cells:
        print("nothing to map yet -- run: flightdebrief import raw-igc/")
        for warning in result.warnings:
            print(f"  ! {warning}")
        return 0

    print(
        f"LIFT MAP across {result.n_flights} flights "
        f"({result.total_hours:.1f} hours airborne)"
    )
    print(
        f"  {result.cell_m:.0f} m cells, shown where at least "
        f"{result.min_flights} separate flights visited."
        f"  {result.n_cells_below_threshold} cell(s) hidden for falling short."
    )
    print(
        f"  Site median air-relative lift is {result.median_lift_ms:+.2f} m/s,"
        " so that is the line between better and worse than typical."
    )
    for warning in result.warnings:
        print(f"  ! {warning}")

    def table(title: str, cells: list, note: str) -> None:
        print(f"\n{title}")
        print(f"  {note}")
        print(
            f"  {'latitude':>9} {'longitude':>10} {'mean':>7} {'vs site':>8}"
            f" {'best':>7} {'flights':>8} {'minutes':>8} {'height':>7}"
        )
        for cell in cells:
            print(
                f"  {cell.lat:9.4f} {cell.lon:10.4f} {cell.mean_lift_ms:+7.2f}"
                f" {cell.mean_lift_ms - result.median_lift_ms:+8.2f}"
                f" {cell.best_lift_ms:+7.2f} {cell.n_flights:8d}"
                f" {cell.seconds / 60:8.1f} {cell.mean_alt_m:6.0f} m"
            )

    table(
        "STRONGEST AIR",
        result.cells[: args.top],
        "Ranked by mean lift. A cell near the flight threshold is one or two"
        " good days, not a feature.",
    )

    # The same ranking with a higher bar: cells that have proved themselves
    # over many separate days.
    proven_bar = max(result.min_flights + 2, 5)
    proven = result.ranked(proven_bar)
    if proven:
        table(
            f"MOST CONSISTENT (visited on {proven_bar}+ flights)",
            proven[: args.top],
            "These are the ones worth planning around.",
        )

    sinkiest = sorted(result.cells, key=lambda c: c.mean_lift_ms)[:5]
    table("WORST AIR", sinkiest, "Where the air has reliably gone down.")

    print(
        "\n  This maps where you flew, not where lift is: a blank area is one"
        "\n  you have never visited. It also marks where thermals were"
        "\n  contacted, which is downwind of whatever set them off."
    )
    return 0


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
    "heatmap": cmd_heatmap,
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

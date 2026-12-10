#!/usr/bin/env python3
"""Recapture the frontend test fixtures from the real backend.

The fixtures under frontend/src/__tests__/fixtures/ are verbatim API
responses, which is what makes the component tests catch mismatches a type
declaration cannot -- a field that is really null, an empty array where the
UI assumed a row. They were originally captured by hand; this script does it
reproducibly, so changing the API shape is a one-command update rather than
an invitation to hand-edit JSON until the tests pass.

Run it after any change to a response shape:

    uv run python scripts/capture_fixtures.py

It imports every flight in raw-igc/ into a throwaway database, so it needs
those logs present, and it reaches the network once to fetch the elevation
tile if the cache is cold.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parent.parent
RAW_IGC = ROOT / "raw-igc"
OUT = ROOT / "frontend" / "src" / "__tests__" / "fixtures"

# The two flights the component tests are built around: a long thermic
# flight, and the sledder that exercises every "no data" path (no worked
# lift, no turns that gained, no thermals).
THERMIC = "nishant.20261113-125046.igc"
SLEDDER = "nishant.20261109-132055.igc"

# Matches what the committed fixtures have always used.
SERIES_POINTS = 300


def main() -> int:
    flights = sorted(RAW_IGC.glob("*.igc"))
    if not flights:
        print(f"error: no IGC files in {RAW_IGC}")
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        os.environ["FLIGHTDEBRIEF_DB"] = str(Path(tmp) / "fixtures.db")
        from flightdebrief import store

        conn = store.connect()
        results, failures = store.import_directory(RAW_IGC, conn)
        conn.commit()
        for name, error in failures:
            print(f"  skipped {name}: {error}")

        by_file = {r.source_file: r.flight_id for r in results}
        missing = [f for f in (THERMIC, SLEDDER) if f not in by_file]
        if missing:
            print(f"error: fixtures need these flights, which are absent: {missing}")
            return 1

        from fastapi.testclient import TestClient
        from flightdebrief.web.api import app

        client = TestClient(app)
        thermic_id, sledder_id = by_file[THERMIC], by_file[SLEDDER]

        captures = {
            "flights.json": "/api/flights",
            "flight-detail.json": f"/api/flights/{thermic_id}",
            "flight-sledder.json": f"/api/flights/{sledder_id}",
            # Decimated hard on purpose: the component tests exercise
            # shapes and code paths, not resolution, and a full-resolution
            # series is a 400 kB fixture that slows every run.
            "series.json": f"/api/flights/{thermic_id}/series?max_points={SERIES_POINTS}",
            "series-sledder.json": (
                f"/api/flights/{sledder_id}/series?max_points={SERIES_POINTS}"
            ),
            "trends.json": "/api/trends",
            "heatmap.json": "/api/heatmap",
            "polar.json": "/api/polar",
        }

        OUT.mkdir(parents=True, exist_ok=True)
        for name, url in captures.items():
            response = client.get(url)
            if response.status_code != 200:
                print(f"error: {url} returned {response.status_code}")
                return 1
            payload = response.json()
            # source_available depends on where the files sit on this
            # machine; the committed fixtures assume they are present.
            if isinstance(payload, dict) and "source_available" in payload:
                payload["source_available"] = True
            # Compact, not pretty-printed: these are captured data, never
            # hand-edited, and one number per line turns a decimated series
            # into a 400 kB file and an unreadable diff.
            (OUT / name).write_text(json.dumps(payload) + "\n")
            print(f"  wrote {name}")

    print(f"\ncaptured {len(captures)} fixture(s) from {len(results)} flight(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

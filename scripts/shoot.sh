#!/usr/bin/env bash
# Screenshot the running web app with headless Chrome.
#
# The frontend is the one part of this project that tests cannot fully
# check: a component can render, pass every assertion, and still be wrong
# on screen. This drives a real browser so the result can be looked at.
#
#   ./scripts/shoot.sh                      # all views, light and dark
#   ./scripts/shoot.sh '#/flights/12'       # one route
#
# A view that degrades to "there is no data for this" is worth shooting in
# that state too, which needs a route argument against an empty database --
# the default run only ever sees the full logbook.
#
# Output goes to .screenshots/ (gitignored).
set -euo pipefail

CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
PORT="${PORT:-8145}"
OUT="${OUT:-.screenshots}"
HEIGHT="${HEIGHT:-2400}"

[ -x "$CHROME" ] || { echo "No Chrome at $CHROME (set CHROME=...)" >&2; exit 1; }

mkdir -p "$OUT"
rm -rf "$OUT/profile"

started=""
if ! curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
  echo "starting server on $PORT"
  uv run flightdebrief serve --port "$PORT" > "$OUT/server.log" 2>&1 &
  started=$!
  for _ in $(seq 1 30); do
    curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 && break
    sleep 1
  done
fi
# `uv run` spawns the server as a child, so killing the wrapper alone
# leaves uvicorn holding the port -- which is how stray servers survive a
# screenshot run. Take the children first, then the wrapper.
cleanup() {
  [ -n "$started" ] || return 0
  pkill -P "$started" 2>/dev/null || true
  kill "$started" 2>/dev/null || true
  wait "$started" 2>/dev/null || true
}
trap cleanup EXIT

shoot() {  # name, route, theme
  local name="$1" route="$2" theme="${3:-}"
  local url="http://127.0.0.1:$PORT/$route"
  # The app follows prefers-color-scheme unless the toggle has stamped a
  # choice. Blink exposes that preference directly: 1 = light, 2 = dark.
  local prefs=""
  [ "$theme" = "light" ] && prefs="--blink-settings=preferredColorScheme=1"
  [ "$theme" = "dark" ] && prefs="--blink-settings=preferredColorScheme=2"
  "$CHROME" --headless --disable-gpu --no-sandbox \
    --user-data-dir="$OUT/profile-$name" \
    --virtual-time-budget=12000 \
    --window-size=1400,"$HEIGHT" \
    --hide-scrollbars \
    $prefs \
    --screenshot="$OUT/$name.png" \
    "$url" 2>/dev/null
  echo "  $OUT/$name.png  ($route${theme:+, $theme})"
}

if [ $# -gt 0 ]; then
  shoot "custom" "$1"
  exit 0
fi

first=$(curl -fsS "http://127.0.0.1:$PORT/api/flights" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(max(d, key=lambda f: f["airtime_s"] or 0)["id"] if d else 1)')

echo "shooting:"
shoot list   ""
shoot detail "#/flights/$first"
shoot trends "#/trends"
shoot lift   "#/lift"
shoot polar  "#/polar"
shoot detail-light "#/flights/$first" light
shoot lift-light "#/lift" light
shoot polar-light "#/polar" light

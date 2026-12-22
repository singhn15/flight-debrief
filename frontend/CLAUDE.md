# Frontend reference (`frontend/`)

Loaded when you work in this directory. Root `CLAUDE.md` has the commands, the conventions and the working
agreements (always run `scripts/t js` for tests and look at `scripts/shoot.sh` output for any UI change).

## Frontend (`frontend/src`, React 19 + TypeScript + Vite, Leaflet)

**Shape.** `App.tsx`: hash routing with no router dependency (`#/` list, `#/flights/<id>`,
`#/trends`, `#/lift`, `#/polar`), a theme toggle (Auto/Light/Dark; stamps `data-theme`). Views carry
their settings in the hash query (`#/trends?group=month`); the route parser must ignore it and the
Trends view writes it with `replaceState` (a filter click must not add a back-stack entry).
`api.ts` is the typed client; its interfaces **mirror the backend dataclasses** and every nullable
field is nullable because the backend turns NaN into null. `format.ts`: a null metric renders as an
em dash, never zero.

**`api.ts` error handling.** `errorMessage()` guarantees a **non-empty** string. Views test the
message for truthiness to decide whether to show an error, and an empty one once produced a
perpetual spinner instead of the failure (regression-tested).

**Components.**
- `ui.tsx`: Card, Stat/StatGrid, `Legend` (every swatch carries its label), Spinner, ErrorNote,
  `Warnings` (analysis caveats are shown prominently, never tucked away; a precise-looking number
  would otherwise mislead), and the table view every chart falls back to.
- `Barograph.tsx`: inline SVG, not a chart library (the overlay bands need exact alignment). Three
  height references: **terrain** (absolute altitude with the ground silhouette filled in; default
  wherever elevation data exists), **launch** (relative to launch), **ground** (AGL). It uses
  `alt_msl_m` against `ground_elev_m`, never raw `alt_m`. `hasTerrain()` checks the arrays exist,
  not just the flag: an old cached response has neither, and `undefined !== 'none'` once crashed it.
  The ground is painted **over** the turn/lift bands (they happened in the air and must not show
  through the hillside). A calibration-closure note is shown. The SVG `aria-label` must keep the
  stable opening "Height against time" in every mode (tests query it). The hover tooltip includes
  "Above ground" and "Ground" rows.
- `TrackMap.tsx`: plain Leaflet (one effect, one map, no wrapper dependency). One polyline per
  sample pair so each takes its own vario colour (a multi-colour path is not expressible). **Call
  `fitBounds` before adding any layer**: a view-less map throws from deep in the renderer
  (`Polyline._clipPoints`). Failures are caught so the flight page survives, but the fallback
  prints the real error: a placeholder that hides failure is indistinguishable from a map that
  never worked. A marker follows the barograph cursor. Launch/landing labelled, not colour-coded.
- `mapkit.ts`: shared by both maps. Base layers: OpenTopoMap (default; contours + hillshade, the
  terrain is the context; max zoom 17), Street, Satellite; choice remembered in localStorage.
  Fullscreen uses the native Fullscreen API and calls `invalidateSize` after the CSS transition.
- `FlightFlags.tsx`: evidence chips are real `<button>`s (keyboard + pointer). A chip calls the
  **same `onHover(sourceIndex)` channel** the lift tables use; `FlightDetail` owns one `cursorIdx`
  feeding the barograph crosshair, the track marker, the lift tables and the flags. There is
  deliberately no second highlight mechanism and no extra chart bands (a flight can cite 18 turn
  entries). No flags = silence, not an empty-state card (7/28 flights have none).
- `LiftOpportunities.tsx`: worked and missed side by side (a list of misses alone reads as
  scolding, worked alone flatters); categorical slots 1-2 (blue, orange) always with text labels.

**Pages.**
- `FlightList`: sortable, **nulls always sort last** in either direction; flag-count column shows a
  dash for null (imported before flags existed = "not measured").
- `FlightDetail`: keyed by flight id so state resets on remount; section order: stat grid (the
  "Lowest above ground" tile only with terrain) -> barograph (+legend incl. "Ground") -> ground track
  -> flags -> lift worked vs missed -> turning -> thermals -> "Air and wing" (vario, baseline sink)
  -> wind (error bar beside the figure and both cross-checks shown) -> launch area (incl. track
  shape) -> minute by minute.
- `LiftMap`: coloured against the band's median, diverging, capped at +-1 m/s of difference; opacity
  carries confidence; base tiles dimmed (`BASE_DIM` 0.45) so the grid can dominate; a hairline in
  the fill colour closes seams between squares; band buttons are labelled **from backend-reported
  thresholds** (never repeated numbers); the `unknown` button is hidden unless populated; climb
  starts drawn as markers; uses `site_n_flights` for empty-state wording.
- `Polar`: **no line through the points** (a polar is a curve; one or two points do not make one);
  a sink with unknown airspeed is a horizontal **band** across all speeds, never a dot at ground
  speed; error bars on both axes in muted ink; headline carries the combined error (the airmass term
  is ~3x the statistical); weight selector (85-115 kg) re-weights via the square-root rule; the
  rejected flights are shown in a table as the evidence the detector discriminates; with no
  qualifying flight it says what flight would produce one. SVG size comes from the viewBox aspect
  ratio (a pixel height beside `width:100%` letterboxes the drawing).
- `Trends` + `trends.ts`: small multiples, one metric per facet (no legend needed), **bars** (flights
  are discrete events on uneven dates, a line would imply interpolation), shared hover across facets,
  a **grouping** control (per flight / weekly / monthly) that averages within each bucket (means, not
  totals), and a **range** filter (all time, 30 days, 90 days, 12 months, custom from/to) measured
  from the **latest flight, not today**. Dates parsed to local midnight (`new Date('YYYY-MM-DD')`
  shifts by UTC). Trend direction is a **t-test on the slope vs its own standard error with
  df-aware critical values** (df 1 -> 12.71): three monthly points establish nothing. The headline
  shows the hovered bar, else the latest (without hover it was stuck on the last bar).

**Styling and charts.** `index.css` defines tokens in **three blocks that must stay in step**: bare
`:root` (light), `@media (prefers-color-scheme: dark)` guarded by `:root:where(:not([data-theme="light"]))`,
and `:root[data-theme="dark"]`. Palette is the dataviz skill's validated one; categorical slots
(blue/orange/aqua) validated all-pairs in both modes; aqua is under 3:1 on the light surface so it is
always labelled. Vario/lift is **diverging** (blue climb, red sink, neutral grey midpoint; never a
rainbow). Terrain tokens (`--terrain`, `--terrain-edge`) are deliberately outside the categorical
slots: the ground is a backdrop, not a series. Rules: identity never by colour alone (legend + label),
text wears text tokens not series colours, recessive grid/axes, thin marks, 2 px surface gap between
adjacent fills, hover layer on every plotted chart. Load the `dataviz` skill before touching charts.

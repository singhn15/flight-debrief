---
name: flight-debrief
description: Debrief a paragliding IGC flight log — airtime, where the height went, lift found vs lift converted into climb.
disable-model-invocation: true
argument-hint: "path to an .igc file (defaults to the newest in raw-igc/)"
---

Debrief one flight for the pilot. Everything numeric comes from the
`flightdebrief` package — your job is to read its output and say what it
means. Never recompute, estimate, or infer a number yourself: if a figure
isn't in the JSON, say it isn't available.

## Run the analysis

```
uv run flightdebrief analyze <path.igc> --json
```

If no path was given, use the most recently dated file in `raw-igc/`. If the
argument names a flight by date rather than path (e.g. "the 13th"), match it
against the filenames, which are `nishant.YYYYMMDD-HHMMSS.igc`.

The text report (`uv run flightdebrief analyze <path>`, no `--json`) is also
available and shows per-segment and per-minute tables. Read the JSON for
narration; point the pilot at the text report when they want the detail.

## What to say

Lead with the three questions this project exists to answer, in this order.
Keep it short — a few sentences per section, naming the specific numbers.
Report what the flight shows; don't assume a particular weakness going in.

**1. How was the flight?** Airtime, height lost, max height above launch,
distance. One line. `metrics.airtime_s`, `height_lost_pressure_m`,
`max_alt_above_launch_m`, `track_length_m`.

**2. Where did the height go?** Use `metrics.near_launch_s` (time spent
within `near_launch_radius_m` of launch), `alt_above_launch_at_3min_m`, and
`metrics.per_minute` to trace the altitude profile — where height was gained
and where it drained away. Compare `airtime_s` against
`pure_glide_airtime_s`: the ratio (`airtime_vs_pure_glide_ratio`) is how
much the flight beat a pure glide. A ratio near 1.0 means it was
essentially a sledder.

**3. Lift found vs lift converted.** The core of the analysis:

- `segments.lift` — every stretch of rising air. The
  `net_heading_change_deg` on each is the tell: a large value means the lift
  was turned in, a small one means it was flown straight through. Count the
  straight-through ones and name the largest by `start_utc` and `gain_m`.
- `segments.turn_summary` — `share_of_turns_gaining` is the headline
  progress metric. Report `n_gained`/`n_lost`, `total_gain_m` against
  `total_loss_m`. Turns that lost height were turns in sinking air.
- `segments.thermals` and `segments.glide.achieved_glide_ratio` — what
  actually got cored, and the real glide performance through real air.
- `metrics.mean_vario_straight_ms` vs `mean_vario_turning_ms` — if turning
  is better than straight, the air rewarded circling that day.

Then, briefly:

**Caveats.** Surface anything in the top-level `warnings` array verbatim in
substance — they exist because a precise-looking number would otherwise
mislead. In particular never present `wind` as measured: report
`wind.speed_kmh`/`from_deg` only alongside `wind.confidence`, and when
confidence is low say the circle-drift cross-check spread
(`circle_drift_min_kmh` to `circle_drift_max_kmh`) disagrees with the fit.

## Honesty rules

These logs come from a phone at 1 Hz, so be blunt about what they can and
cannot show:

- Pressure altitude is ISA-referenced, not QNH. Relative numbers (gain,
  vario, glide ratio) are solid; absolute height above sea level is
  approximate and drifts day to day.
- `baseline_sink_ms` is this flight's measured neutral-glide sink, not the
  wing's polar. It shifts with loading and with how much of the log was
  straight flying.
- Lift inferred from a vario trace is a hint that air was rising, not proof
  it would have sustained a climb. A single brush may be an unworkable
  bubble; repeated hits on the same patch are the real signal.
- Turning costs sink, so not every "flew through lift" was a mistake.
- On flights under ~10 minutes, thermal, wind and glide-ratio figures rest
  on very little data. Say so rather than printing confident numbers.

Do not invent coaching advice beyond what the numbers support, and do not
compare against other flights unless the pilot asks and you actually run
those files too — multi-flight trends are a later phase, not something to
estimate from memory.

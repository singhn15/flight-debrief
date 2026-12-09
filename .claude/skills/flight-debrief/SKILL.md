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

- `opportunities.summary` is the direct answer. `conversion_rate` is the
  share of lift encounters that became climb; `n_worked` against `n_missed`;
  `height_gained_worked_m` against `height_missed_estimate_m`. Say the
  estimate is an upper bound — it assumes each encounter would have
  sustained a climb.
- `opportunities.missed` is ranked worst-first by lift × duration. Name the
  top two or three by `start_utc`, `airmass_lift_ms` and `alt_m`.
- `opportunities.repeat_patches` matters more than any single miss: these
  are groups of encounters in the same place. One brush may have been an
  unworkable bubble; the same patch hit three times is a real signal. Lead
  with these when they exist.
- `opportunities.worked` — what did get converted. Mention it: a list of
  misses alone misrepresents the flight.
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
mislead.

For wind, always pair `wind.speed_kmh`/`from_deg` with `wind.confidence` and
`wind.source`. `circle-drift` means it was measured from the drift of
`n_circles` circles; `whole-flight fit` means there were no circles and the
figure is an inference worth little. On a `low` confidence flight say so
rather than quoting the number flatly.

If `altitude_source` is `gnss`, the log had no usable barometer and every
height and climb figure came from GPS altitude. Say that before quoting any
vario-derived number from that flight.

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

Do not invent advice beyond what the numbers support.

## Comparing across flights

Only when asked, and only from real data — never from memory. There is a
stored history and a trend command:

```
uv run flightdebrief list            # every stored flight
uv run flightdebrief trends --json   # metrics over time
```

`trends` reports a direction only where the change across flights exceeds
the scatter between them, and otherwise says "no clear trend". Respect that:
on a handful of flights, most of what looks like progress is the weather.
Do not read a trend into two endpoints.

There is also a lift map pooling every stored flight onto a grid:

```
uv run flightdebrief heatmap --json
```

Use it when the pilot asks where lift is at their site. Lead with the
*most consistent* squares (those visited on many separate flights), not the
strongest ones — a square near the flight threshold is one or two good days.
Always repeat its two limits: it maps where they flew rather than where lift
is, and it marks where thermals were contacted, which is downwind of the
trigger.

The same data is browsable at `uv run flightdebrief serve`, which is worth
pointing the pilot at when they want the barograph, the track map or the
lift map rather than numbers.

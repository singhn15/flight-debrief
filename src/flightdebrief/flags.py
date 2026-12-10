"""Evidence-linked flags: rule-based observations that cite their own seconds.

Everything else in this package reports a number. A flag makes a *claim*,
which is a much easier thing to get wrong and a much harder thing for a
pilot to argue with -- so the hard constraint here is that a flag is not
shippable without an evidence pointer. Every one carries the exact index
range into the airborne series that triggered it, which is what lets the UI
put the reader on the barograph and the track map at that moment instead of
asking them to take a verdict on trust. `compute_flags` drops any flag whose
rule produced no evidence rather than emitting a bare assertion.

Three design decisions worth stating, because each one is a place this
feature could have become noise:

**Nothing is recomputed that already exists.** The rules compose
`segments.turns`, `opportunities.missed` and the measured baseline sink.
A rule that re-derived its own turn detector would eventually disagree with
the turn table on the same page, and the pilot would have no way to tell
which one was lying.

**Firing rates were measured, not assumed.** A flag that fires on every
flight carries no information -- it is a label, not an observation. Each
threshold below was chosen against the 28 real logs in this repository and
the measured rate is recorded in config.py beside the number. Two of the
three sit under a quarter of flights; the launch one is deliberately higher
and the comment there explains why that is the honest answer rather than a
tuning failure.

**Several of these are only meaningful in context**, which the wording has
to carry rather than the rule. Starting a turn in sink once is how a pilot
finds out whether anything is there; doing it repeatedly is a habit that
costs height. So that rule claims repetition and says so, and the two rules
whose single occurrence *is* the finding say that instead. None of them
claims a mistake: turning costs sink, a bubble may not have sustained, and
gliding out early is the right call on a dead day. What a flag asserts is
that something specific happened at a specific time, with the seconds
attached.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import Config
from .geo import haversine
from .metrics import FlightMetrics, fmt_utc
from .opportunities import Opportunities
from .parser import FixSeries
from .segments import Segments
from .series import DerivedSeries


@dataclass
class FlagEvidence:
    """One stretch of flight that triggered a flag.

    `start_idx` and `end_idx` are inclusive indices into the *airborne*
    series -- the same index space `LiftSegment`, `Turn` and
    `LiftOpportunity` use, so the frontend maps them onto the decimated
    chart samples with the mechanism it already has for those and does not
    need a second one.
    """

    start_idx: int
    end_idx: int
    start_utc: str
    duration_s: float
    # What this particular span shows, short enough to label a control.
    label: str


@dataclass
class Flag:
    """One rule-based observation about a flight.

    `rule` is a stable identifier so a future trend view can follow one rule
    across a season without parsing prose. `headline` is the claim;
    `detail` is what the claim does and does not mean, which is where the
    honest limits live. `evidence` is never empty -- see the module
    docstring.
    """

    rule: str
    headline: str
    detail: str
    evidence: list[FlagEvidence] = field(default_factory=list)


def _span(
    t: np.ndarray, a: int, b: int, label: str
) -> FlagEvidence:
    return FlagEvidence(
        start_idx=int(a),
        end_idx=int(b),
        start_utc=fmt_utc(float(t[a])),
        duration_s=float(t[b] - t[a]),
        label=label,
    )


def left_launch_early(
    fixes: FixSeries, series: DerivedSeries, config: Config
) -> Flag | None:
    """Did the flight commit to a glide out before working the launch area?

    Two conditions, and the second is what makes the first worth saying.
    The pilot was outside `near_launch_radius_m` within
    `flag_left_launch_within_s` of takeoff *and never came back*, and had
    not been more than `flag_left_launch_min_gain_m` above launch height at
    any point before going.

    The "and never came back" matters: a thermal turn that drifts briefly
    across the radius and returns is not leaving, and a rule keyed on the
    first crossing would call it leaving on three quarters of these flights
    instead of three fifths. So the departure measured is the last outbound
    crossing -- the one that stuck.

    Distance from launch is recomputed here rather than threaded through
    from metrics.py. It is one haversine over the track, microseconds, and
    the alternative is a new array on FlightMetrics that exists only to
    save it.
    """
    t = fixes.t_s.astype(float)
    pa = fixes.pressure_alt_m
    dist = haversine(fixes.lat[0], fixes.lon[0], fixes.lat, fixes.lon)
    outside = dist > config.near_launch_radius_m
    if not np.any(outside):
        return None

    inside = np.flatnonzero(~outside)
    # Index 0 is the launch point itself, so there is always an inside
    # sample and this cannot address before the start of the array.
    last_inside = int(inside[-1])
    if last_inside >= len(dist) - 1:
        return None  # ended the flight inside the radius; never left
    leave_idx = last_inside + 1

    elapsed = float(t[leave_idx] - t[0])
    if elapsed > config.flag_left_launch_within_s:
        return None

    gain_before = float(np.max(pa[: leave_idx + 1]) - pa[0])
    if gain_before > config.flag_left_launch_min_gain_m:
        return None

    radius = int(config.near_launch_radius_m)
    height_at_departure = float(pa[leave_idx] - pa[0])
    # "climbed 0 m above launch" is technically what the number says and a
    # strange thing to read, so the common case gets its own wording.
    climb_phrase = (
        "never having got above launch height"
        if gain_before < 1.0
        else f"having climbed only {gain_before:.0f} m above launch"
    )
    return Flag(
        rule="left_launch_early",
        headline=f"Left the launch area {elapsed / 60:.1f} min after takeoff",
        detail=(
            f"You were more than {radius} m from launch {elapsed:.0f} s after "
            f"takeoff and did not return, {climb_phrase} before going "
            f"({height_at_departure:+.0f} m at the crossing). That is a "
            "committed glide out rather than a mistake -- on a day with "
            "nothing working at launch it is the right call. The claim is "
            "only that the decision was made early, with the seconds "
            "attached so you can see what the air was doing at the time."
        ),
        evidence=[
            _span(
                t,
                0,
                leave_idx,
                f"takeoff to {radius} m out, {height_at_departure:+.0f} m",
            )
        ],
    )


def turns_started_in_sink(
    fixes: FixSeries,
    series: DerivedSeries,
    config: Config,
    metrics: FlightMetrics,
    segments: Segments,
) -> Flag | None:
    """Turns begun on no lift signal, and lost height for it.

    A turn entered after several seconds of air that was sinking *relative
    to this flight's neutral glide* was begun on nothing: the pilot
    committed to the extra sink a bank costs without a reading to justify
    it. Measured against the baseline rather than against zero for the
    reason the whole worked/missed split exists -- a vario reading of
    -0.8 m/s in air doing nothing is the wing, not the day.

    Both gates matter and they guard different failures:

    - the **count** gate, because one such turn is not a habit, it is how a
      pilot finds out whether anything is there. The claim this flag makes
      is repetition, so it has to see repetition.
    - the **share** gate, because a raw count rises with airtime and turn
      count regardless of how well the flight was flown. Without it the
      96-minute flight with 97 turns fires and the 12-minute sledder that
      started a third of its turns on nothing does not, which is exactly
      backwards. This is the same trap store.py's TREND_METRICS comment
      records for `n_missed`.

    The altitude test uses `Turn.alt_change_m`, which carries the
    prototype's known weakness that entry and exit drift are included. That
    is tolerable here: a turn is only counted when the air was *also*
    sinking on entry, so a turn mislabelled by a metre or two of drift
    cannot clear both conditions on its own.
    """
    turns = segments.turns
    baseline = metrics.baseline_sink_ms
    if not turns or np.isnan(baseline):
        return None

    t = fixes.t_s.astype(float)
    air_lift = series.vario_ms - baseline
    window = config.flag_turn_entry_window_s

    hits: list[tuple[float, int, int, float]] = []
    for turn in turns:
        entry = int(np.searchsorted(t, t[turn.start_idx] - window, side="left"))
        approach = air_lift[entry : turn.start_idx + 1]
        if len(approach) == 0:
            continue
        mean_air = float(np.mean(approach))
        if mean_air >= -config.flag_turn_entry_sink_ms:
            continue
        if turn.alt_change_m >= 0:
            continue
        hits.append((mean_air, entry, turn.end_idx, turn.alt_change_m))

    share = len(hits) / len(turns)
    if (
        len(hits) < config.flag_turns_in_sink_min_count
        or share < config.flag_turns_in_sink_min_share
    ):
        return None

    # Worst entry first: the pilot reading this wants the clearest example,
    # not the chronologically first one.
    hits.sort(key=lambda hit: hit[0])
    lost = sum(hit[3] for hit in hits)
    return Flag(
        rule="turns_started_in_sink",
        headline=(
            f"{len(hits)} of {len(turns)} turns were started in sinking air"
        ),
        detail=(
            f"{share * 100:.0f}% of this flight's turns began after "
            f"{window:.0f} s of air sinking faster than its own neutral "
            f"glide, and then lost height -- {abs(lost):.0f} m between them. "
            "One of those is a search: a pilot has to turn to find out "
            f"whether anything is there. {len(hits)} is a pattern, and the "
            "bank costs sink every time. Each entry is cited below, worst "
            "first."
        ),
        evidence=[
            _span(t, entry, end, f"entered at {mean_air:+.1f} m/s air, {change:+.0f} m")
            for mean_air, entry, end, change in hits
        ],
    )


def strong_lift_flown_through(
    fixes: FixSeries,
    config: Config,
    opportunities: Opportunities,
) -> Flag | None:
    """Rising air strong enough and long enough to have been worth a circle.

    Composes `opportunities.missed`, which has already done the work: it
    found straight flight through air rising above `missed_lift_margin_ms`
    and carries each encounter's index range. This rule only raises the bar.
    0.6 m/s over 6 s is the right gate for the conversion-rate statistic,
    where the point is to count everything the flight touched; it is far too
    low to make a claim about, firing on 26 of these 28 flights. At
    `flag_strong_lift_ms` over `flag_strong_lift_min_duration_s` the
    encounter is strong enough and lasted long enough that one circle would
    have settled whether it was real.

    Unlike the turn rule, this one does not need repetition. A single
    encounter at this strength is a specific, checkable event the pilot can
    look at and judge for themselves, which is the whole point of attaching
    the seconds.
    """
    t = fixes.t_s.astype(float)
    strong = [
        opp
        for opp in opportunities.missed
        if opp.airmass_lift_ms >= config.flag_strong_lift_ms
        and opp.duration_s >= config.flag_strong_lift_min_duration_s
        # Belt and braces: `missed` is built from samples below the turn-rate
        # threshold, so the heading change is already small. Asserting it
        # here means the flag's own wording ("without turning") is checked
        # against the track rather than inherited from the detector.
        and opp.flew_straight_through
    ]
    if not strong:
        return None

    strong.sort(key=lambda opp: -opp.score)
    best = strong[0]
    count_phrase = (
        "One encounter, with air rising"
        if len(strong) == 1
        else f"{len(strong)} encounters, each with air rising"
    )
    return Flag(
        rule="strong_lift_flown_through",
        headline=(
            f"Flew straight through {len(strong)} patch"
            f"{'' if len(strong) == 1 else 'es'} of strong lift"
        ),
        detail=(
            f"{count_phrase} at least {config.flag_strong_lift_ms:.1f} m/s "
            "relative to this flight's neutral glide for at least "
            f"{config.flag_strong_lift_min_duration_s:.0f} s, crossed without "
            f"turning -- the strongest at {best.peak_airmass_lift_ms:+.1f} m/s "
            f"peak over {best.duration_s:.0f} s. Turning costs sink and a "
            "brush of lift may have been a bubble that would not have "
            "sustained, so this is not automatically a mistake. At this "
            "strength and this duration it was worth one circle to find out."
        ),
        evidence=[
            _span(
                t,
                opp.start_idx,
                opp.end_idx,
                f"{opp.airmass_lift_ms:+.1f} m/s air for {opp.duration_s:.0f} s",
            )
            for opp in strong
        ],
    )


def compute_flags(
    fixes: FixSeries,
    series: DerivedSeries,
    config: Config,
    metrics: FlightMetrics,
    segments: Segments,
    opportunities: Opportunities,
) -> list[Flag]:
    """Every flag that fires on this flight, in a fixed rule order.

    The order is the order of the rules below, not firing strength or time:
    a stable order is what keeps the golden snapshots and the UI from
    reshuffling because one flight's numbers moved slightly.

    A rule returning a flag with no evidence is a bug in that rule, not
    something to pass on to the reader -- an unlinked claim is precisely
    what this feature exists to avoid -- so it is dropped here.
    """
    candidates = [
        left_launch_early(fixes, series, config),
        turns_started_in_sink(fixes, series, config, metrics, segments),
        strong_lift_flown_through(fixes, config, opportunities),
    ]
    return [flag for flag in candidates if flag is not None and flag.evidence]

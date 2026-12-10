/** Rule-based observations, each linked to the seconds that triggered it.
 *
 * The whole point of this panel is the link. A line of text saying "you
 * started turning in sink" is an assertion the pilot has to take on trust;
 * the same line with a control that puts the barograph crosshair and the
 * track marker on the exact entry is a claim they can check and overrule.
 * So the evidence chips are not decoration — they are what makes the panel
 * shippable, and a flag that arrives without any is dropped by the backend
 * rather than rendered bare.
 *
 * The link reuses the existing hover channel: a chip calls the same
 * `onHover(sourceIndex)` the lift tables call, which `FlightDetail` already
 * feeds to the barograph's `highlightIdx` and the track map's. There is
 * deliberately no second highlight mechanism and no extra overlay band on
 * the chart — a flight can cite eighteen turn entries, and eighteen more
 * bands would bury the three the chart already draws.
 *
 * Each chip carries its own start time and label as text. Identity is never
 * colour here: there is no colour coding at all, because these are
 * observations of different kinds rather than categories of one thing.
 */
import type { Flag } from '../api'
import { Card } from './ui'
import { duration } from '../format'
import './flags.css'

export function FlightFlags({
  flags,
  onHover,
}: {
  flags: Flag[] | undefined
  onHover?: (sourceIndex: number | null) => void
}) {
  // No flags is a real and common result — 7 of this logbook's 28 flights
  // have none — so it gets silence rather than an empty-state card telling
  // the pilot nothing happened. `undefined` is the same silence for a
  // response captured before flags existed.
  if (!flags || flags.length === 0) return null

  return (
    <Card
      title="What stood out"
      subtitle="Rule-based observations, not verdicts. Each one cites the seconds that set it off — hover a time to find it on the chart and the track."
    >
      <ul
        className="flag-list"
        onPointerLeave={() => onHover?.(null)}
      >
        {flags.map((flag) => (
          <li key={flag.rule} className="flag">
            <h3 className="flag-headline">{flag.headline}</h3>
            <p className="flag-detail">{flag.detail}</p>
            <div className="flag-evidence">
              <span className="flag-evidence-label">
                {flag.evidence.length === 1 ? 'Evidence' : `Evidence (${flag.evidence.length})`}
              </span>
              {flag.evidence.map((span) => (
                <button
                  key={`${span.start_idx}-${span.end_idx}`}
                  type="button"
                  className="flag-chip"
                  // Pointer and keyboard both, so the link is not
                  // mouse-only: the chip is a button precisely so it can be
                  // tabbed to and read out.
                  onPointerEnter={() => onHover?.(span.start_idx)}
                  onFocus={() => onHover?.(span.start_idx)}
                  onBlur={() => onHover?.(null)}
                  onClick={() => onHover?.(span.start_idx)}
                  title={`${span.start_utc} UTC for ${duration(span.duration_s)} — ${span.label}`}
                >
                  <span className="flag-chip-time tnum">{span.start_utc}</span>
                  <span className="flag-chip-label">{span.label}</span>
                </button>
              ))}
            </div>
          </li>
        ))}
      </ul>
    </Card>
  )
}

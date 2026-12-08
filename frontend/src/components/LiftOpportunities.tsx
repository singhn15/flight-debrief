/** Lift worked and lift missed, side by side.
 *
 * The pair is the point: a list of missed chances alone reads as a scolding,
 * and a list of worked climbs alone flatters. Shown together they answer the
 * question the flight actually poses — of the rising air you touched, how
 * much did you turn into height?
 *
 * Colour: categorical slots 1 and 2 (blue, orange), the highest-separation
 * adjacent pair in the palette, always paired with a text label.
 */
import { useState } from 'react'
import type { LiftOpportunity, Opportunities } from '../api'
import { Card, DataTable, Legend, Stat, StatGrid } from './ui'
import { degrees, duration, metres, percent, signedMetres, vario } from '../format'
import './lift.css'

export function LiftOpportunities({
  opportunities,
  onHover,
}: {
  opportunities: Opportunities
  onHover?: (sourceIndex: number | null) => void
}) {
  const { summary, worked, missed, repeat_patches: patches } = opportunities
  const total = summary.n_worked + summary.n_missed

  if (total === 0) {
    return (
      <Card title="Lift worked vs missed">
        <p className="muted-note">
          No lift encounters clearing the detection thresholds on this flight.
          {opportunities.baseline_sink_ms === null
            ? ' The flight had no straight-flight samples to measure a neutral sink rate against, so lift could not be estimated.'
            : ' In still or sinking air there is nothing to convert.'}
        </p>
      </Card>
    )
  }

  return (
    <Card
      title="Lift worked vs missed"
      subtitle={`Air-relative lift is the climb rate minus this flight's measured neutral sink of ${vario(opportunities.baseline_sink_ms)}, so these figures describe the air rather than the wing.`}
    >
      <StatGrid>
        <Stat
          label="Lift converted"
          value={percent(summary.conversion_rate)}
          hint={`${summary.n_worked} worked, ${summary.n_missed} flown through`}
          tone={
            summary.conversion_rate !== null && summary.conversion_rate >= 0.5
              ? 'good'
              : 'neutral'
          }
        />
        <Stat
          label="Gained from lift"
          value={signedMetres(summary.height_gained_worked_m)}
        />
        <Stat
          label="Left on the table"
          value={`~${metres(summary.height_missed_estimate_m)}`}
          hint="upper bound; assumes each would have sustained"
        />
        <Stat
          label="Patches hit twice or more"
          value={summary.n_repeat_patches}
          hint="repeat hits are the real signal"
        />
      </StatGrid>

      <ConversionBar
        worked={summary.n_worked}
        missed={summary.n_missed}
      />

      {patches.length > 0 && (
        <div className="patches">
          <h3>Patches you passed more than once</h3>
          <p>
            One brush of lift may have been an unworkable bubble. The same
            patch hit repeatedly is worth a turn next time.
          </p>
          <ul>
            {patches.slice(0, 4).map((group, i) => (
              <li key={i}>
                <strong>{group.length} hits</strong> near{' '}
                {metres(group[0].alt_m)} —{' '}
                {group
                  .slice(0, 5)
                  .map((item) => item.start_utc)
                  .join(', ')}
                {group.length > 5 ? ` and ${group.length - 5} more` : ''}
              </li>
            ))}
          </ul>
        </div>
      )}

      <OpportunityTables worked={worked} missed={missed} onHover={onHover} />
    </Card>
  )
}

/** A single stacked bar: worked against missed. Two segments, each directly
 *  labelled, with a 2px surface gap between them. */
function ConversionBar({
  worked,
  missed,
}: {
  worked: number
  missed: number
}) {
  const total = worked + missed
  const workedPct = (worked / total) * 100
  return (
    <div className="conversion">
      <div className="conversion-bar" role="img"
        aria-label={`${worked} lift encounters worked, ${missed} flown through`}>
        {worked > 0 && (
          <div
            className="conversion-worked"
            style={{ width: `${workedPct}%` }}
          />
        )}
        {missed > 0 && (
          <div
            className="conversion-missed"
            style={{ width: `${100 - workedPct}%` }}
          />
        )}
      </div>
      <Legend
        items={[
          { color: 'var(--series-1)', label: `${worked} worked` },
          { color: 'var(--series-2)', label: `${missed} flown through` },
        ]}
      />
    </div>
  )
}

function OpportunityTables({
  worked,
  missed,
  onHover,
}: {
  worked: LiftOpportunity[]
  missed: LiftOpportunity[]
  onHover?: (sourceIndex: number | null) => void
}) {
  const [tab, setTab] = useState<'missed' | 'worked'>(
    missed.length > 0 ? 'missed' : 'worked',
  )
  const rows = tab === 'missed' ? missed : worked

  return (
    <div className="opportunity-tables">
      <div className="toggle-group" style={{ marginBottom: 12 }}>
        <button
          aria-pressed={tab === 'missed'}
          onClick={() => setTab('missed')}
        >
          Flown through ({missed.length})
        </button>
        <button
          aria-pressed={tab === 'worked'}
          onClick={() => setTab('worked')}
        >
          Worked ({worked.length})
        </button>
      </div>

      {rows.length === 0 ? (
        <p className="muted-note">
          {tab === 'missed'
            ? 'Every lift encounter on this flight was turned in.'
            : 'No lift was converted into a climb on this flight.'}
        </p>
      ) : (
        <div
          onPointerLeave={() => onHover?.(null)}
          className="hover-rows"
        >
          <DataTable
            caption={
              tab === 'missed'
                ? 'Ranked by air-relative lift × duration — the biggest chances first. Hover a row to find it on the chart.'
                : 'Ranked by height gained. Hover a row to find it on the chart.'
            }
            columns={[
              { key: 'time', label: 'Start (UTC)' },
              { key: 'dur', label: 'Duration', align: 'right' },
              { key: 'air', label: 'Air rising', align: 'right' },
              { key: 'peak', label: 'Peak', align: 'right' },
              { key: 'alt', label: 'Height', align: 'right' },
              { key: 'turned', label: 'Turned', align: 'right' },
              {
                key: 'outcome',
                label: tab === 'missed' ? 'Possible gain' : 'Gained',
                align: 'right',
              },
            ]}
            rows={rows.map((item) => ({
              time: (
                <span
                  onPointerEnter={() => onHover?.(item.start_idx)}
                  className="hover-cell"
                >
                  {item.start_utc}
                </span>
              ),
              dur: duration(item.duration_s),
              air: vario(item.airmass_lift_ms, 1),
              peak: vario(item.peak_airmass_lift_ms, 1),
              alt: metres(item.alt_m),
              turned: degrees(Math.abs(item.degrees_turned)),
              outcome:
                tab === 'missed'
                  ? `~${metres(item.airmass_lift_ms * item.duration_s)}`
                  : signedMetres(item.alt_change_m),
            }))}
          />
        </div>
      )}
    </div>
  )
}

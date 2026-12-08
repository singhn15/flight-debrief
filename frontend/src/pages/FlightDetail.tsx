/** One flight in full: the numbers, the barograph, the track, and both
 *  sides of the lift question. */
import { useEffect, useState } from 'react'
import {
  api,
  ApiError,
  errorMessage,
  type FlightDetail as Detail,
  type FlightSeries,
} from '../api'
import { Barograph } from '../components/Barograph'
import { TrackMap } from '../components/TrackMap'
import { LiftOpportunities } from '../components/LiftOpportunities'
import {
  Card,
  DataTable,
  ErrorNote,
  Legend,
  Spinner,
  Stat,
  StatGrid,
  Warnings,
} from '../components/ui'
import {
  compass,
  degrees,
  duration,
  hhmm,
  km,
  metres,
  minutes,
  num,
  pct100,
  percent,
  shortDate,
  signedMetres,
  speed,
  vario,
} from '../format'

export function FlightDetail({
  flightId,
  onBack,
}: {
  flightId: number
  onBack: () => void
}) {
  const [detail, setDetail] = useState<Detail | null>(null)
  const [series, setSeries] = useState<FlightSeries | null>(null)
  const [seriesError, setSeriesError] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [cursorIdx, setCursorIdx] = useState<number | null>(null)

  // App keys this component by flightId, so switching flights remounts it
  // and every piece of state starts fresh — no manual reset needed here.
  useEffect(() => {
    let active = true

    void (async () => {
      try {
        const loaded = await api.flight(flightId)
        if (!active) return
        setDetail(loaded)
      } catch (err) {
        if (active) setError(errorMessage(err))
        return
      }
      try {
        const loaded = await api.series(flightId)
        if (active) setSeries(loaded)
      } catch (err) {
        // The summary is still fully usable without the charts, so this is
        // a notice rather than a page-level failure.
        if (active) {
          setSeriesError(
            err instanceof ApiError
              ? err.message
              : 'Could not load the fix-level data for the charts.',
          )
        }
      }
    })()

    return () => {
      active = false
    }
  }, [flightId])

  if (error) {
    return (
      <ErrorNote
        title="Could not load this flight"
        detail={error}
        action={
          <button className="btn" onClick={onBack} style={{ marginTop: 10 }}>
            Back to flights
          </button>
        }
      />
    )
  }

  if (!detail) return <Spinner label="Loading flight" />

  const { analysis } = detail
  const m = analysis.metrics
  const seg = analysis.segments
  const opp = analysis.opportunities
  const wind = analysis.wind

  return (
    <>
      <header className="detail-head">
        <button className="btn" onClick={onBack}>
          ← All flights
        </button>
        <div>
          <h1>{shortDate(analysis.date)}</h1>
          <p>
            {hhmm(m.launch_time_local)}–{hhmm(m.landing_time_local)} local ·{' '}
            {analysis.glider ?? 'unknown wing'} · {analysis.source_file}
          </p>
        </div>
      </header>

      <Warnings items={analysis.warnings} />

      <Card title="The flight">
        <StatGrid>
          <Stat label="Airtime" value={duration(m.airtime_s)} />
          <Stat
            label="Height above launch"
            value={signedMetres(m.max_alt_above_launch_m)}
            hint={`peak ${metres(m.max_alt_m)}`}
          />
          <Stat
            label="Total climb"
            value={metres(m.total_climb_m)}
            hint={`${metres(m.total_descent_m)} down`}
          />
          <Stat
            label="Track"
            value={km(m.track_length_m)}
            hint={`${km(m.straight_line_m)} launch to landing`}
          />
          <Stat
            label="Achieved glide"
            value={num(seg.glide.achieved_glide_ratio, 1)}
            hint="through real air"
          />
          <Stat
            label="Beat a pure glide by"
            value={
              m.airtime_vs_pure_glide_ratio
                ? `${m.airtime_vs_pure_glide_ratio.toFixed(2)}×`
                : '–'
            }
            hint={
              m.pure_glide_airtime_s
                ? `glide would be ${minutes(m.pure_glide_airtime_s, 0)}`
                : undefined
            }
          />
        </StatGrid>
      </Card>

      <Card
        title="Height against time"
        subtitle={
          series
            ? `${series.n_fixes.toLocaleString()} fixes${series.decimation > 1 ? `, drawn 1 in ${series.decimation}` : ''}. Hover to read any moment; the track map follows.`
            : undefined
        }
      >
        {seriesError ? (
          <ErrorNote title="Charts unavailable" detail={seriesError} />
        ) : !series ? (
          <Spinner label="Loading track" />
        ) : (
          <>
            <Barograph
              series={series}
              segments={seg}
              worked={opp.worked}
              missed={opp.missed}
              highlightIdx={cursorIdx}
              onHover={setCursorIdx}
            />
            <Legend
              items={[
                { color: 'var(--text-primary)', label: 'Height', shape: 'line' },
                { color: 'var(--axis)', label: 'Turning' },
                { color: 'var(--series-1)', label: 'Lift worked' },
                { color: 'var(--series-2)', label: 'Lift flown through' },
              ]}
            />
          </>
        )}
      </Card>

      {series && !seriesError && (
        <Card
          title="Ground track"
          subtitle="Coloured by climb rate. Markers show where lift was worked or flown through."
        >
          <TrackMap
            series={series}
            worked={opp.worked}
            missed={opp.missed}
            highlightIdx={cursorIdx}
          />
        </Card>
      )}

      <LiftOpportunities
        opportunities={opp}
        onHover={setCursorIdx}
      />

      <Card title="Turning">
        <StatGrid>
          <Stat
            label="Turns"
            value={seg.turn_summary.n_turns}
            hint={`${seg.turn_summary.n_big_circles} full circles`}
          />
          <Stat
            label="Turns that gained"
            value={percent(seg.turn_summary.share_of_turns_gaining)}
            hint={`${seg.turn_summary.n_gained} of ${seg.turn_summary.n_turns}`}
          />
          <Stat
            label="Gained in turns"
            value={signedMetres(seg.turn_summary.total_gain_m)}
          />
          <Stat
            label="Lost in turns"
            value={signedMetres(seg.turn_summary.total_loss_m)}
          />
          <Stat
            label="Straight vs turning"
            value={`${pct100(m.pct_straight)} / ${pct100(m.pct_turning)}`}
            hint={`vario ${vario(m.mean_vario_straight_ms)} vs ${vario(m.mean_vario_turning_ms)}`}
          />
        </StatGrid>
      </Card>

      {seg.thermals.length > 0 && (
        <Card
          title={`Thermals (${seg.thermals.length})`}
          subtitle="Climbs clearing both the minimum gain and minimum duration."
        >
          <DataTable
            columns={[
              { key: 'time', label: 'Start (UTC)' },
              { key: 'dur', label: 'Duration', align: 'right' },
              { key: 'gain', label: 'Gain', align: 'right' },
              { key: 'avg', label: 'Average', align: 'right' },
              { key: 'peak', label: 'Peak', align: 'right' },
            ]}
            rows={seg.thermals.map((thermal) => ({
              time: thermal.start_utc,
              dur: duration(thermal.duration_s),
              gain: signedMetres(thermal.gain_m),
              avg: vario(thermal.avg_climb_ms),
              peak: vario(thermal.peak_climb_ms),
            }))}
          />
        </Card>
      )}

      <Card title="Air and wing">
        <StatGrid>
          <Stat
            label="Measured neutral sink"
            value={vario(m.baseline_sink_ms)}
            hint="this flight, not a polar"
          />
          <Stat label="Best climb" value={vario(m.max_climb_ms)} />
          <Stat label="Worst sink" value={vario(m.max_sink_ms)} />
          <Stat
            label="Time climbing"
            value={pct100(m.pct_time_climbing)}
            hint={`${pct100(m.pct_time_level)} level`}
          />
          <Stat
            label="Average speed"
            value={speed(m.avg_speed_kmh)}
            hint={`${speed(m.speed_p10_kmh)}–${speed(m.speed_p90_kmh)} typical`}
          />
        </StatGrid>
      </Card>

      <Card
        title="Wind"
        subtitle={
          wind.confidence === 'low'
            ? 'Poorly constrained on this flight — a hint, not a measurement.'
            : 'Fitted from the whole flight and cross-checked against circle drift.'
        }
      >
        <StatGrid>
          <Stat
            label="Fitted wind"
            value={speed(wind.speed_kmh)}
            hint={`from ${degrees(wind.from_deg)} (${compass(wind.from_deg)})`}
            tone={wind.confidence === 'low' ? 'warn' : 'neutral'}
          />
          <Stat
            label="Confidence"
            value={wind.confidence}
            hint={
              wind.circle_drift_min_kmh !== null
                ? `circles gave ${speed(wind.circle_drift_min_kmh)}–${speed(wind.circle_drift_max_kmh)}`
                : 'no circles to cross-check'
            }
          />
          <Stat
            label="Fitted airspeed"
            value={speed(wind.fitted_airspeed_kmh)}
          />
        </StatGrid>
      </Card>

      <Card
        title="Launch area"
        subtitle={`Time spent within ${metres(m.near_launch_radius_m)} of launch, and the early altitude profile.`}
      >
        <StatGrid>
          <Stat label="Near launch" value={duration(m.near_launch_s)} />
          <Stat
            label="Height vs launch at 3 min"
            value={signedMetres(m.alt_above_launch_at_3min_m)}
          />
          <Stat
            label="Track shape"
            value={`${metres(m.track_shape.spread_along_m)} × ${metres(m.track_shape.spread_across_m)}`}
            hint={`axis ${degrees(m.track_shape.axis_bearing_deg)} — long and narrow is a ridge beat`}
          />
        </StatGrid>
      </Card>

      {m.per_minute.length > 0 && (
        <Card
          title="Minute by minute"
          subtitle="Minutes since takeoff, not clock minutes."
        >
          <DataTable
            columns={[
              { key: 'minute', label: 'Min', align: 'right' },
              { key: 'alt', label: 'Height', align: 'right' },
              { key: 'change', label: 'Change', align: 'right' },
              { key: 'vario', label: 'Vario', align: 'right' },
              { key: 'speed', label: 'Speed', align: 'right' },
              { key: 'heading', label: 'Heading', align: 'right' },
              { key: 'dist', label: 'From launch', align: 'right' },
            ]}
            rows={m.per_minute.map((row) => ({
              minute: row.minute,
              alt: metres(row.alt_m),
              change: signedMetres(row.alt_change_m),
              vario: vario(row.avg_vario_ms),
              speed: speed(row.avg_speed_kmh),
              heading: degrees(row.mean_heading_deg),
              dist: km(row.dist_from_launch_m, 1),
            }))}
          />
        </Card>
      )}
    </>
  )
}

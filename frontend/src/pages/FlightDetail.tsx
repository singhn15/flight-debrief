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
import { FlightFlags } from '../components/FlightFlags'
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
          {/* Height above launch says how the climb went; height above the
              ground says whether there was anywhere to go. Only shown when
              an elevation model was available at import. */}
          {analysis.terrain?.source &&
            analysis.terrain.source !== 'none' &&
            analysis.terrain.min_agl_m !== null && (
              <Stat
                label="Lowest above ground"
                value={metres(analysis.terrain.min_agl_m)}
                hint={`peak ${metres(analysis.terrain.max_agl_m)} above terrain`}
              />
            )}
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
                ...(series.terrain_source && series.terrain_source !== 'none'
                  ? [{ color: 'var(--terrain)', label: 'Ground' }]
                  : []),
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

      {/* Below the two charts, next to the lift tables, for the same reason
          those are here: hovering an evidence chip moves the barograph
          crosshair and the track marker, and a control whose effect happens
          off-screen above the fold is not a link to anything. Both panels
          drive the one `cursorIdx`. */}
      <FlightFlags flags={analysis.flags} onHover={setCursorIdx} />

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
          wind.source === 'circle-fit'
            ? `Fitted to ${wind.n_fit_circles} circle${wind.n_fit_circles === 1 ? '' : 's'} — while circling, you and the thermal move downwind together, so solving each circle for its own drift measures the wind${wind.n_fit_circles_rejected > 0 ? `. ${wind.n_fit_circles_rejected} more turn${wind.n_fit_circles_rejected === 1 ? ' was' : 's were'} too partial or too irregular to fit` : ''}.`
            : wind.source === 'circle-drift'
              ? `Measured from the drift of ${wind.n_circles} circle centre${wind.n_circles === 1 ? '' : 's'}; no single circle was complete and steady enough to fit on its own.`
              : 'Inferred from the whole flight, which assumes a constant airspeed no pilot actually flies. See the caveat above.'
        }
      >
        <StatGrid>
          <Stat
            label="Wind"
            value={speed(wind.speed_kmh)}
            hint={
              wind.from_deg !== null
                ? `from ${degrees(wind.from_deg)} (${compass(wind.from_deg)})`
                : undefined
            }
            tone={wind.confidence === 'low' ? 'warn' : 'neutral'}
          />
          {/* The error bar, where there is a fitted one. Shown next to the
              figure rather than buried: a wind of 4 ± 2 km/h and one of
              4 ± 0.4 support completely different decisions. */}
          {wind.speed_stderr_kmh !== null && (
            <Stat
              label="Give or take"
              value={`± ${wind.speed_stderr_kmh.toFixed(1)}`}
              hint={
                wind.from_stderr_deg !== null
                  ? `km/h, and ± ${wind.from_stderr_deg.toFixed(0)}° on the direction`
                  : 'km/h — too light to have a direction'
              }
            />
          )}
          <Stat
            label="Confidence"
            value={wind.confidence}
            hint={
              wind.fit_reduced_chi_square !== null
                ? wind.fit_reduced_chi_square > 1
                  ? `circles disagree ${Math.sqrt(wind.fit_reduced_chi_square).toFixed(1)}× more than their own error bars, so the range above is widened to match`
                  : 'circles agree within their error bars'
                : wind.n_fit_circles === 1
                  ? 'one circle, so nothing to cross-check it against'
                  : 'no circle could be fitted'
            }
          />
          {/* Both cross-checks. Neither feeds the headline, and that is the
              point of showing them: two methods that share no algebra
              landing on the same wind is the only evidence available that
              either is right. */}
          {wind.drift_agreement_deg !== null && (
            <Stat
              label="Circle-centre check"
              value={degrees(wind.drift_agreement_deg)}
              hint={`apart from differencing successive circle centres (${speed(wind.drift_speed_kmh)} from ${degrees(wind.drift_from_deg)}) — an independent measurement of the same wind`}
            />
          )}
          {wind.direction_agreement_deg !== null && (
            <Stat
              label="Whole-flight check"
              value={degrees(wind.direction_agreement_deg)}
              hint={`apart from the whole-flight airspeed fit (${speed(wind.fit_speed_kmh)} from ${degrees(wind.fit_from_deg)}), which reads about 2 km/h high`}
            />
          )}
          {wind.speed_p25_kmh !== null && wind.n_circles > 1 && (
            <Stat
              label="Middle half of circles"
              value={`${wind.speed_p25_kmh.toFixed(0)}–${wind.speed_p75_kmh?.toFixed(0)}`}
              hint={`km/h — the spread between circle centres, and ${percent(wind.direction_consistency)} agreement on direction`}
            />
          )}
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
            value={trackShapeLabel(
              m.track_shape.spread_along_m,
              m.track_shape.spread_across_m,
            )}
            hint={`${metres(m.track_shape.spread_along_m)} along axis ${degrees(m.track_shape.axis_bearing_deg)} × ${metres(m.track_shape.spread_across_m)} across`}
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

/** How the ground track is shaped: elongated means the flight went down a
 *  line, roundish means it stayed local and circled. On this pilot's logs
 *  the three longest flights are the three roundest. */
function trackShapeLabel(alongM: number, acrossM: number): string {
  const ratio = alongM / Math.max(acrossM, 1)
  if (ratio > 2.5) return 'Went down a line'
  if (ratio < 1.6) return 'Stayed local'
  return 'Between the two'
}

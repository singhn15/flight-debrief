/** The wing's own sink against its own airspeed.
 *
 * Ozone publishes no polar for the Geo 6 and a thermic flight cannot supply
 * one, so this view exists to show how little the data supports as much as
 * what it does. Three deliberate choices follow from that:
 *
 * **No line through the points.** A polar is a curve, and drawing one
 * through one or two measurements would be inventing its shape. The marks
 * are plotted and left unjoined; the axes show the region a real curve would
 * occupy so the gap is visible rather than hidden.
 *
 * **A sink with no airspeed is drawn as a band, not a dot.** A flight with
 * no complete 360 in it has nothing to measure the wind from, so its sink is
 * known and its speed is not. That is a horizontal band spanning every
 * speed, which is exactly what was measured. Putting it at its ground speed
 * would be a quiet lie.
 *
 * **The rejections are shown.** 24 of the 28 flights here were thrown out
 * for having lift in them. Those are the evidence that the detector is not
 * simply calling everything calm, so they get a table rather than being
 * filtered away behind the result.
 *
 * With no qualifying flight at all the view says so and describes the flight
 * that would produce one, instead of rendering an empty chart.
 */
import { useMemo, useState } from 'react'
import { useEffect } from 'react'
import { api, errorMessage, type Polar as PolarData, type PolarPoint } from '../api'
import {
  Card,
  DataTable,
  Empty,
  ErrorNote,
  Legend,
  Spinner,
  Stat,
  StatGrid,
  Warnings,
} from '../components/ui'
import { metres, num, speed, vario } from '../format'
import '../components/charts.css'

/** Sink scales as the square root of wing loading, and for one wing the area
 *  cancels out of the ratio — so a measured point moves to another all-up
 *  weight on the weight ratio alone. This is why not knowing which size Geo 6
 *  this is does not block re-weighting. */
function sinkAtWeight(sink: number, measured: number, target: number): number {
  return sink * Math.sqrt(target / measured)
}

export function Polar() {
  const [data, setData] = useState<PolarData | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    void (async () => {
      try {
        const result = await api.polar()
        if (active) setData(result)
      } catch (err) {
        if (active) setError(errorMessage(err))
      }
    })()
    return () => {
      active = false
    }
  }, [])

  if (error) return <ErrorNote title="Could not build the polar" detail={error} />
  if (!data) {
    return <Spinner label="Checking every flight for still air — this takes a few seconds" />
  }
  if (data.n_flights === 0) {
    return (
      <Empty
        title="Nothing to measure yet"
        detail="Import some flights and this will look through them for still air."
      />
    )
  }

  const rejected = data.flights.filter((f) => !f.is_calm)
  const calm = data.flights.filter((f) => f.is_calm)

  return (
    <>
      <Warnings items={data.warnings} />

      {data.best_point === null ? (
        <NoPoints data={data} />
      ) : (
        <Measured data={data} point={data.best_point} />
      )}

      {calm.length > 0 && (
        <Card
          title="The flights that qualified"
          subtitle={`${calm.length} of ${data.n_flights}. Same wing at the same weight on every one of them, so if the air were truly still they would all read the same sink. The spread between them is the air, not the wing — which is why it is the error bar that matters.`}
        >
          <CalmTable data={data} />
        </Card>
      )}

      <Card
        title={`The ${rejected.length} flights that did not`}
        subtitle="Not a list of failures — the point of the check. A detector that found still air on a boomy day would be useless, and these are what show it does not."
      >
        <RejectedTable data={data} />
      </Card>

      <Card title="Flying a better test">
        <p className="polar-prose">{data.required}</p>
      </Card>
    </>
  )
}

function NoPoints({ data }: { data: PolarData }) {
  return (
    <Card
      title="No polar yet"
      subtitle={`None of the ${data.n_flights} flights here was flown in air still enough to measure the wing against.`}
    >
      <p className="polar-prose">
        A vario reads the wing's sink plus whatever the air is doing, and it
        cannot separate the two. On a thermic day the air wins, so an average
        over such a flight describes the weather rather than the glider — which
        is why nothing is plotted here instead of something approximate.
      </p>
      <p className="polar-prose">
        What would produce a point is below.
      </p>
    </Card>
  )
}

function Measured({ data, point }: { data: PolarData; point: PolarPoint }) {
  const systematic = data.airmass_systematic_ms
  // Two error terms, and the airmass one is several times the larger. Quoting
  // only the statistical error would make the result look three times more
  // certain than it is, so the headline carries the combined figure.
  const combined = Math.hypot(point.sink_stderr_ms, systematic ?? 0)

  return (
    <>
      <Card
        title="Measured sink"
        subtitle={`From ${point.n_segments} straight, steady stretches totalling ${Math.round(point.total_duration_s)} s on ${data.best_point_file ?? 'one flight'}. One glide at one trim setting is one point on the polar, not a curve.`}
      >
        <StatGrid>
          <Stat
            label="Sink"
            value={`${point.sink_ms.toFixed(2)} m/s`}
            hint={`± ${combined.toFixed(2)} all in (± ${point.sink_stderr_ms.toFixed(2)} from the glide itself)`}
          />
          <Stat
            label="Airspeed"
            value={speed(point.airspeed_kmh, 1)}
            hint={
              point.airspeed_stderr_kmh === null
                ? 'wind could not be measured'
                : `± ${point.airspeed_stderr_kmh.toFixed(1)} km/h, mostly the wind estimate`
            }
          />
          <Stat
            label="Glide ratio"
            value={num(point.glide_ratio, 2)}
            hint="through the air, at this one speed"
          />
          <Stat
            label="At all-up weight"
            value={`${point.at_weight_kg.toFixed(0)} kg`}
            hint={
              data.wing_loading_kg_m2 === null
                ? 'you told us this — no IGC field carries it'
                : `${data.wing_loading_kg_m2.toFixed(2)} kg/m²`
            }
          />
        </StatGrid>

        <PolarChart data={data} />

        <p className="muted-note" style={{ marginTop: 14 }}>
          Measured at a mean {metres(point.mean_alt_m)}, where the air is
          thinner. Reduced to sea level that is{' '}
          <strong>{point.sink_sea_level_ms.toFixed(2)} m/s</strong> at{' '}
          <strong>{speed(point.airspeed_sea_level_kmh, 1)}</strong> — both axes
          carry the same density factor, so the glide ratio does not move.
        </p>
      </Card>

      <Card
        title="The same point at another weight"
        subtitle="Sink goes as the square root of wing loading, and the wing area cancels out of the ratio — so this transfers on the weight alone, which is just as well, since the log records the glider as “Ozone/Geo 6” with no size."
      >
        <Reweight point={point} />
      </Card>
    </>
  )
}

const WEIGHT_STEPS = [-15, -10, -5, 0, 5, 10, 15]

function Reweight({ point }: { point: PolarPoint }) {
  const [weight, setWeight] = useState(point.at_weight_kg)
  const shifted = sinkAtWeight(point.sink_ms, point.at_weight_kg, weight)

  return (
    <>
      <div className="filters">
        <div className="filter">
          <span className="filter-label" id="weight-label">
            All-up weight
          </span>
          <div className="toggle-group" role="group" aria-labelledby="weight-label">
            {WEIGHT_STEPS.map((delta) => {
              const value = point.at_weight_kg + delta
              return (
                <button
                  key={delta}
                  aria-pressed={weight === value}
                  onClick={() => setWeight(value)}
                >
                  {value.toFixed(0)} kg
                </button>
              )
            })}
          </div>
        </div>
      </div>
      <StatGrid>
        <Stat
          label={`Sink at ${weight.toFixed(0)} kg`}
          value={`${shifted.toFixed(2)} m/s`}
          hint={`${(shifted - point.sink_ms >= 0 ? '+' : '') + (shifted - point.sink_ms).toFixed(2)} m/s against the measured ${point.at_weight_kg.toFixed(0)} kg`}
        />
        <Stat
          label="Airspeed there"
          value={speed(
            point.airspeed_kmh === null
              ? null
              : point.airspeed_kmh * Math.sqrt(weight / point.at_weight_kg),
            1,
          )}
          hint="speed scales the same way, so the glide ratio is unchanged"
        />
        <Stat
          label="Glide ratio"
          value={num(point.glide_ratio, 2)}
          hint="weight moves both axes together and cancels"
        />
      </StatGrid>
    </>
  )
}

const W = 520
const H = 260
// Top padding leaves room for the y-axis title to sit clear above the plot.
// Dropping it inside the frame puts it straight through the topmost tick.
const PAD = { top: 26, right: 18, bottom: 34, left: 48 }

function PolarChart({ data }: { data: PolarData }) {
  const withSpeed = data.points.filter((p) => p.airspeed_kmh !== null)
  const speedOnlyUnknown = data.points.filter((p) => p.airspeed_kmh === null)

  const scales = useMemo(() => {
    const speeds = withSpeed.map((p) => p.airspeed_kmh as number)
    const sinks = data.points.map((p) => p.sink_ms)
    // Padded to the region a real polar would occupy, so the emptiness
    // either side of one measurement is visible rather than cropped away.
    const xMin = Math.min(25, ...speeds.map((s) => s - 6))
    const xMax = Math.max(48, ...speeds.map((s) => s + 6))
    const yMin = Math.min(-2.0, ...sinks.map((s) => s - 0.4))
    const x = (v: number) =>
      PAD.left + ((v - xMin) / (xMax - xMin)) * (W - PAD.left - PAD.right)
    const y = (v: number) =>
      PAD.top + ((0 - v) / (0 - yMin)) * (H - PAD.top - PAD.bottom)
    return { x, y, xMin, xMax, yMin }
  }, [data.points, withSpeed])

  const xTicks = []
  for (let v = Math.ceil(scales.xMin / 5) * 5; v <= scales.xMax; v += 5) xTicks.push(v)
  const yTicks = []
  for (let v = 0; v >= scales.yMin; v -= 0.5) yTicks.push(v)

  return (
    <div className="chart-wrap" style={{ marginTop: 16 }}>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="chart polar-chart"
        role="img"
        aria-label={
          `Sink against airspeed. ${withSpeed.length} measured point(s): ` +
          withSpeed
            .map(
              (p) =>
                `${(p.airspeed_kmh as number).toFixed(1)} km/h at ${p.sink_ms.toFixed(2)} m/s`,
            )
            .join('; ') +
          (speedOnlyUnknown.length
            ? `. ${speedOnlyUnknown.length} further flight(s) measured sink but not airspeed.`
            : '') +
          ' No curve is drawn: the data supports points, not a shape.'
        }
      >
        {yTicks.map((v) => (
          <g key={`y${v}`}>
            <line
              x1={PAD.left}
              x2={W - PAD.right}
              y1={scales.y(v)}
              y2={scales.y(v)}
              className={v === 0 ? 'axis' : 'grid'}
            />
            <text x={PAD.left - 7} y={scales.y(v) + 3.5} className="tick tick-y">
              {v.toFixed(1)}
            </text>
          </g>
        ))}
        {xTicks.map((v) => (
          <text
            key={`x${v}`}
            x={scales.x(v)}
            y={H - PAD.bottom + 15}
            className="tick tick-x"
          >
            {v}
          </text>
        ))}
        <line
          x1={PAD.left}
          x2={PAD.left}
          y1={PAD.top}
          y2={H - PAD.bottom}
          className="axis"
        />
        <text x={W - PAD.right} y={H - 6} className="axis-title" textAnchor="end">
          airspeed, km/h
        </text>
        <text x={0} y={10} className="axis-title">
          sink, m/s
        </text>

        {/* Sink known, airspeed not: a band across every speed, because that
            is the honest extent of what was measured. */}
        {speedOnlyUnknown.map((p, i) => (
          <g key={`band${i}`}>
            <line
              x1={PAD.left}
              x2={W - PAD.right}
              y1={scales.y(p.sink_ms)}
              y2={scales.y(p.sink_ms)}
              className="polar-unknown-speed"
            />
            <title>
              {`${p.sink_ms.toFixed(2)} m/s — airspeed unknown (no complete circle to measure the wind from)`}
            </title>
          </g>
        ))}

        {/* Measured points. Error bars on both axes, and no line between
            them: two points do not make a curve. */}
        {withSpeed.map((p, i) => {
          const cx = scales.x(p.airspeed_kmh as number)
          const cy = scales.y(p.sink_ms)
          const dx = p.airspeed_stderr_kmh ?? 0
          const total = Math.hypot(p.sink_stderr_ms, data.airmass_systematic_ms ?? 0)
          return (
            <g key={`pt${i}`} className="polar-point">
              <line
                x1={scales.x((p.airspeed_kmh as number) - dx)}
                x2={scales.x((p.airspeed_kmh as number) + dx)}
                y1={cy}
                y2={cy}
                className="polar-error"
              />
              <line
                x1={cx}
                x2={cx}
                y1={scales.y(p.sink_ms - total)}
                y2={scales.y(p.sink_ms + total)}
                className="polar-error"
              />
              <circle cx={cx} cy={cy} r={5} className="polar-dot" />
              <title>
                {`${(p.airspeed_kmh as number).toFixed(1)} ± ${dx.toFixed(1)} km/h, ` +
                  `${p.sink_ms.toFixed(2)} ± ${total.toFixed(2)} m/s, ` +
                  `glide ${p.glide_ratio?.toFixed(2)} at ${p.at_weight_kg.toFixed(0)} kg`}
              </title>
            </g>
          )
        })}
      </svg>

      <Legend
        items={[
          { color: 'var(--series-1)', label: 'measured sink and airspeed', shape: 'dot' },
          {
            color: 'var(--series-2)',
            label: 'sink measured, airspeed unknown',
            shape: 'line',
          },
        ]}
      />
      <p className="scale-note">
        Error bars span the airmass uncertainty as well as the glide's own, so
        they are wider than the measurement looks. Nothing joins the marks: a
        polar is a curve, and this is not enough of one to draw.
      </p>
    </div>
  )
}

function CalmTable({ data }: { data: PolarData }) {
  const calm = data.flights.filter((f) => f.is_calm)
  return (
    <>
      <DataTable
        columns={[
          { key: 'date', label: 'Flight' },
          { key: 'local', label: 'Launched', align: 'right' },
          { key: 'iqr', label: 'Vario spread', align: 'right' },
          { key: 'best', label: 'Best air', align: 'right' },
          { key: 'circles', label: 'Full circles', align: 'right' },
          { key: 'segs', label: 'Glides', align: 'right' },
          { key: 'sink', label: 'Sink', align: 'right' },
          { key: 'tas', label: 'Airspeed', align: 'right' },
        ]}
        rows={calm.map((f) => ({
          date: f.source_file === data.best_point_file ? `${f.flight_date} (used)` : f.flight_date,
          local: f.launch_time_local?.slice(0, 5) ?? '–',
          iqr: num(f.vario_iqr_ms, 2, ' m/s'),
          best: vario(f.best_sustained_lift_ms),
          circles: f.n_circles,
          segs: f.n_segments,
          sink: f.point ? `${f.point.sink_ms.toFixed(2)} m/s` : '–',
          tas: f.point ? speed(f.point.airspeed_kmh, 1) : '–',
        }))}
      />
      {data.sink_range_ms && data.airmass_systematic_ms !== null && (
        <p className="scale-note">
          These read {data.sink_range_ms[0].toFixed(2)} to{' '}
          {data.sink_range_ms[1].toFixed(2)} m/s — a spread of{' '}
          {(data.sink_range_ms[1] - data.sink_range_ms[0]).toFixed(2)} m/s on
          what is the same wing at the same weight every time. That disagreement
          is air still moving on days that passed the calm test, and at ±
          {data.airmass_systematic_ms.toFixed(2)} m/s it is the largest
          uncertainty here by some way.
        </p>
      )}
    </>
  )
}

function RejectedTable({ data }: { data: PolarData }) {
  const rejected = data.flights.filter((f) => !f.is_calm)
  return (
    <DataTable
      columns={[
        { key: 'date', label: 'Flight' },
        { key: 'iqr', label: 'Vario spread', align: 'right' },
        { key: 'best', label: 'Best air', align: 'right' },
        { key: 'thermals', label: 'Thermals', align: 'right' },
        { key: 'why', label: 'Why it was left out' },
      ]}
      rows={rejected.map((f) => ({
        date: f.flight_date,
        iqr: num(f.vario_iqr_ms, 2, ' m/s'),
        best: vario(f.best_sustained_lift_ms),
        thermals: f.n_thermals,
        why: <span className="polar-reason">{f.reasons[0] ?? '–'}</span>,
      }))}
    />
  )
}

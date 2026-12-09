/** Metrics across flights, as small multiples.
 *
 * Each facet is one metric with one series, so no facet needs a legend —
 * its title names it. Bars rather than lines: flights are discrete events
 * on uneven dates, and a line between them would imply a continuous
 * quantity that was never measured in between.
 *
 * The honest-direction rule matches the CLI: a direction is shown only when
 * the least-squares change across flights exceeds the scatter between them.
 * On a handful of flights almost nothing clears that bar.
 */
import { useEffect, useMemo, useState } from 'react'
import {
  api,
  errorMessage,
  type TrendMetric,
  type Trends as TrendsData,
} from '../api'
import {
  Card,
  DataTable,
  Empty,
  ErrorNote,
  Spinner,
} from '../components/ui'
import { shortDate } from '../format'
import '../components/charts.css'

/** Unit -> how to convert the stored SI value and label it. Precision is
 *  not derived from the unit — the backend declares it per metric, because
 *  a unitless figure like glide ratio still needs decimals. */
const SCALES: Record<string, { factor: number; suffix: string }> = {
  min: { factor: 1 / 60, suffix: ' min' },
  '%': { factor: 100, suffix: '%' },
  km: { factor: 1 / 1000, suffix: ' km' },
  m: { factor: 1, suffix: ' m' },
  'm/s': { factor: 1, suffix: ' m/s' },
}

function scaleFor(meta: TrendMetric) {
  const base = SCALES[meta.unit] ?? { factor: 1, suffix: '' }
  return { ...base, digits: meta.digits ?? 1 }
}

/** Least-squares change across the series, compared against its scatter. */
function trendDirection(
  values: number[],
  better: 'higher' | 'lower',
): { text: string; tone: 'good' | 'bad' | 'flat' } {
  if (values.length < 3) return { text: 'too few flights', tone: 'flat' }

  const n = values.length
  const meanX = (n - 1) / 2
  const meanY = values.reduce((a, b) => a + b, 0) / n
  let num = 0
  let den = 0
  for (let i = 0; i < n; i++) {
    num += (i - meanX) * (values[i] - meanY)
    den += (i - meanX) ** 2
  }
  const slope = den === 0 ? 0 : num / den
  const totalChange = slope * (n - 1)
  const variance =
    values.reduce((acc, v) => acc + (v - meanY) ** 2, 0) / n
  const scatter = Math.sqrt(variance)

  if (scatter === 0 || Math.abs(totalChange) < scatter) {
    return { text: 'no clear trend', tone: 'flat' }
  }
  const improving = (totalChange > 0) === (better === 'higher')
  return {
    text: `${totalChange > 0 ? '↑' : '↓'} ${improving ? 'improving' : 'declining'}`,
    tone: improving ? 'good' : 'bad',
  }
}

export function Trends() {
  const [data, setData] = useState<TrendsData | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [view, setView] = useState<'charts' | 'table'>('charts')

  useEffect(() => {
    void (async () => {
      try {
        setData(await api.trends())
      } catch (err) {
        setError(errorMessage(err))
      }
    })()
  }, [])

  if (error) return <ErrorNote title="Could not load trends" detail={error} />
  if (!data) return <Spinner label="Loading trends" />
  if (data.flights.length === 0) {
    return (
      <Empty
        title="Nothing to trend yet"
        detail="Import some flights and this will chart how they change over time."
      />
    )
  }

  const keys = Object.keys(data.metrics)

  return (
    <Card
      title="Across flights"
      subtitle={`${data.flights.length} flights, oldest first. A trend over this few flights is mostly weather — read a direction, not a verdict.`}
      actions={
        <div className="toggle-group">
          <button
            aria-pressed={view === 'charts'}
            onClick={() => setView('charts')}
          >
            Charts
          </button>
          <button
            aria-pressed={view === 'table'}
            onClick={() => setView('table')}
          >
            Table
          </button>
        </div>
      }
    >
      {view === 'table' ? (
        <TrendTable data={data} />
      ) : (
        <div className="trend-grid">
          {keys.map((key) => (
            <TrendCell key={key} metricKey={key} data={data} />
          ))}
        </div>
      )}
    </Card>
  )
}

function TrendCell({
  metricKey,
  data,
}: {
  metricKey: string
  data: TrendsData
}) {
  const meta = data.metrics[metricKey]
  const scale = scaleFor(meta)

  const points = useMemo(
    () =>
      data.flights.map((flight) => {
        const raw = flight[metricKey]
        return {
          date: flight.flight_date,
          value: typeof raw === 'number' ? raw * scale.factor : null,
        }
      }),
    [data, metricKey, scale.factor],
  )

  const present = points
    .map((p) => p.value)
    .filter((v): v is number => v !== null)

  if (present.length === 0) {
    return (
      <div className="trend-cell">
        <div className="trend-label">{meta.label}</div>
        <p className="trend-note">not available for these flights</p>
      </div>
    )
  }

  const direction = trendDirection(present, meta.better)
  const latest = present[present.length - 1]
  const best =
    meta.better === 'higher' ? Math.max(...present) : Math.min(...present)

  // Bars are drawn from zero where the metric naturally has a zero, and
  // from the minimum where it does not (sink rate is always negative, so a
  // zero baseline would waste the whole plot).
  const lo = Math.min(0, ...present)
  const hi = Math.max(0, ...present)
  const span = hi - lo || 1

  const W = 240
  const H = 44
  const slot = W / points.length
  const barW = Math.max(3, Math.min(18, slot - 3))

  return (
    <div className="trend-cell">
      <div className="trend-head">
        <span className="trend-label">{meta.label}</span>
        <span className="trend-latest tnum">
          {latest.toFixed(scale.digits)}
          {scale.suffix}
        </span>
      </div>
      <p className={`trend-note tone-${direction.tone}`}>
        {direction.text} · best {best.toFixed(scale.digits)}
        {scale.suffix}
      </p>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        width="100%"
        height={H}
        role="img"
        aria-label={`${meta.label} across ${points.length} flights: ${present
          .map((v) => v.toFixed(scale.digits))
          .join(', ')}`}
      >
        <line
          x1={0}
          x2={W}
          y1={H - ((0 - lo) / span) * H}
          y2={H - ((0 - lo) / span) * H}
          className="axis"
        />
        {points.map((point, i) => {
          if (point.value === null) return null
          const zeroY = H - ((0 - lo) / span) * H
          const valueY = H - ((point.value - lo) / span) * H
          const top = Math.min(zeroY, valueY)
          const height = Math.max(2, Math.abs(zeroY - valueY))
          const isLast = i === points.length - 1
          return (
            <rect
              key={i}
              x={i * slot + (slot - barW) / 2}
              y={top}
              width={barW}
              height={height}
              rx={2}
              className={isLast ? 'trend-bar' : 'trend-bar-dim'}
            >
              <title>
                {shortDate(point.date)}: {point.value.toFixed(scale.digits)}
                {scale.suffix}
              </title>
            </rect>
          )
        })}
      </svg>
    </div>
  )
}

function TrendTable({ data }: { data: TrendsData }) {
  const keys = Object.keys(data.metrics)
  return (
    <DataTable
      caption="Every trend metric per flight, oldest first."
      columns={[
        { key: 'date', label: 'Date' },
        ...keys.map((key) => ({
          key,
          label: data.metrics[key].label,
          align: 'right' as const,
        })),
      ]}
      rows={data.flights.map((flight) => {
        const row: Record<string, string> = {
          date: shortDate(flight.flight_date),
        }
        for (const key of keys) {
          const scale = scaleFor(data.metrics[key])
          const raw = flight[key]
          row[key] =
            typeof raw === 'number'
              ? `${(raw * scale.factor).toFixed(scale.digits)}${scale.suffix}`
              : '–'
        }
        return row
      })}
    />
  )
}

/** Metrics across flights, as small multiples.
 *
 * Each facet is one metric with one series, so no facet needs a legend —
 * its title names it. Bars rather than lines: flights are discrete events
 * on uneven dates, and a line between them would imply a continuous
 * quantity that was never measured in between.
 *
 * Hovering any chart highlights the same point in all of them, which is
 * the whole reason to show small multiples rather than nine separate
 * charts: the question is always "what else was true that day".
 *
 * Grouping by week or month averages within each bucket. That is the
 * useful move on this data — a single flight is mostly weather, and the
 * mean over a week starts to show the flying.
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'
import {
  api,
  errorMessage,
  type TrendMetric,
  type Trends as TrendsData,
} from '../api'
import { Card, DataTable, Empty, ErrorNote, Spinner } from '../components/ui'
import {
  GROUPS,
  RANGES,
  type Bucket,
  type GroupKey,
  type RangeKey,
  filterByRange,
  groupFlights,
  trendDirection,
} from '../trends'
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

/** Read the view's settings out of the hash, so a particular slice of the
 *  logbook can be linked to — and so a screenshot can be taken of one. */
function paramsFromHash(): URLSearchParams {
  return new URLSearchParams(window.location.hash.split('?')[1] ?? '')
}

function writeHashParam(key: string, value: string, fallback: string) {
  const params = paramsFromHash()
  if (value === fallback) params.delete(key)
  else params.set(key, value)
  const route = window.location.hash.split('?')[0] || '#/trends'
  const query = params.toString()
  // replaceState rather than assigning location.hash: changing a filter
  // should not add an entry to the back stack for every click.
  window.history.replaceState(null, '', query ? `${route}?${query}` : route)
}

export function Trends() {
  const initial = paramsFromHash()
  const [data, setData] = useState<TrendsData | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [view, setView] = useState<'charts' | 'table'>(
    initial.get('view') === 'table' ? 'table' : 'charts',
  )
  const [range, setRange] = useState<RangeKey>(
    (RANGES.find((r) => r.key === initial.get('range'))?.key ?? 'all') as RangeKey,
  )
  const [custom, setCustom] = useState({
    from: initial.get('from') ?? '',
    to: initial.get('to') ?? '',
  })
  const [group, setGroup] = useState<GroupKey>(
    (GROUPS.find((g) => g.key === initial.get('group'))?.key ?? 'flight') as GroupKey,
  )
  // Shared across every facet, so one hover reads the whole day at once.
  const [hover, setHover] = useState<number | null>(null)

  useEffect(() => {
    void (async () => {
      try {
        setData(await api.trends())
      } catch (err) {
        setError(errorMessage(err))
      }
    })()
  }, [])

  const buckets = useMemo(() => {
    if (!data) return []
    return groupFlights(
      filterByRange(data.flights, range, custom),
      group,
      data.metrics,
    )
  }, [data, range, custom, group])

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
  const groupLabel = GROUPS.find((g) => g.key === group)?.label ?? ''
  const totalFlights = buckets.reduce((n, b) => n + b.count, 0)

  return (
    <Card
      title="Across flights"
      subtitle={
        buckets.length === 0
          ? undefined
          : group === 'flight'
            ? `${buckets.length} flights, oldest first. A trend over this few flights is mostly weather — read a direction, not a verdict.`
            : `${buckets.length} ${group === 'week' ? 'weeks' : 'months'} covering ${totalFlights} flights. Each bar averages the flights in that ${group}, which cancels some of the day-to-day weather.`
      }
      actions={
        <div className="toggle-group">
          <button
            aria-pressed={view === 'charts'}
            onClick={() => {
              setView('charts')
              writeHashParam('view', 'charts', 'charts')
            }}
          >
            Charts
          </button>
          <button
            aria-pressed={view === 'table'}
            onClick={() => {
              setView('table')
              writeHashParam('view', 'table', 'charts')
            }}
          >
            Table
          </button>
        </div>
      }
    >
      <Controls
        range={range}
        onRange={(value) => {
          setRange(value)
          writeHashParam('range', value, 'all')
        }}
        custom={custom}
        onCustom={(value) => {
          setCustom(value)
          writeHashParam('from', value.from, '')
          writeHashParam('to', value.to, '')
        }}
        group={group}
        onGroup={(value) => {
          setGroup(value)
          writeHashParam('group', value, 'flight')
        }}
      />

      {buckets.length === 0 ? (
        <p className="muted-note" style={{ marginTop: 18 }}>
          No flights fall in this range. Widen it, or pick another preset.
        </p>
      ) : view === 'table' ? (
        <TrendTable buckets={buckets} metrics={data.metrics} keys={keys} />
      ) : (
        <div className="trend-grid" onPointerLeave={() => setHover(null)}>
          {keys.map((key) => (
            <TrendCell
              key={key}
              meta={data.metrics[key]}
              metricKey={key}
              buckets={buckets}
              hover={hover}
              onHover={setHover}
              groupLabel={groupLabel}
            />
          ))}
        </div>
      )}
    </Card>
  )
}

function Controls({
  range,
  onRange,
  custom,
  onCustom,
  group,
  onGroup,
}: {
  range: RangeKey
  onRange: (r: RangeKey) => void
  custom: { from: string; to: string }
  onCustom: (c: { from: string; to: string }) => void
  group: GroupKey
  onGroup: (g: GroupKey) => void
}) {
  return (
    <div className="filters">
      <div className="filter">
        <span className="filter-label" id="range-label">
          Range
        </span>
        <div className="toggle-group" role="group" aria-labelledby="range-label">
          {RANGES.map((option) => (
            <button
              key={option.key}
              aria-pressed={range === option.key}
              onClick={() => onRange(option.key)}
            >
              {option.label}
            </button>
          ))}
        </div>
      </div>

      <div className="filter">
        <span className="filter-label" id="group-label">
          Group by
        </span>
        <div
          className="toggle-group"
          role="group"
          aria-labelledby="group-label"
        >
          {GROUPS.map((option) => (
            <button
              key={option.key}
              aria-pressed={group === option.key}
              onClick={() => onGroup(option.key)}
            >
              {option.label}
            </button>
          ))}
        </div>
      </div>

      {range === 'custom' && (
        <div className="filter">
          <span className="filter-label">Dates</span>
          <div className="date-range">
            <input
              type="date"
              aria-label="From date"
              value={custom.from}
              onChange={(e) => onCustom({ ...custom, from: e.target.value })}
            />
            <span aria-hidden="true">–</span>
            <input
              type="date"
              aria-label="To date"
              value={custom.to}
              onChange={(e) => onCustom({ ...custom, to: e.target.value })}
            />
          </div>
        </div>
      )}
    </div>
  )
}

function TrendCell({
  meta,
  metricKey,
  buckets,
  hover,
  onHover,
  groupLabel,
}: {
  meta: TrendMetric
  metricKey: string
  buckets: Bucket[]
  hover: number | null
  onHover: (index: number | null) => void
  groupLabel: string
}) {
  const svgRef = useRef<SVGSVGElement>(null)
  const scale = scaleFor(meta)

  const points = useMemo(
    () =>
      buckets.map((b) => {
        const raw = b.values[metricKey]
        return { bucket: b, value: raw === null ? null : raw * scale.factor }
      }),
    [buckets, metricKey, scale.factor],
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
  const best =
    meta.better === 'higher' ? Math.max(...present) : Math.min(...present)

  // The headline shows the hovered point if there is one, otherwise the
  // most recent. Without the hover the number is stuck on the last bar,
  // which makes the rest of the chart unreadable.
  const active =
    hover !== null && hover >= 0 && hover < points.length ? points[hover] : null
  const shown = active ? active.value : present[present.length - 1]

  // Bars run from zero where the metric has one, and from the minimum
  // where it does not (sink is always negative, so a zero baseline would
  // waste the plot).
  const lo = Math.min(0, ...present)
  const hi = Math.max(0, ...present)
  const span = hi - lo || 1

  const W = 240
  const H = 46
  const slot = W / points.length
  const barW = Math.max(2, Math.min(18, slot - 3))
  const zeroY = H - ((0 - lo) / span) * H

  function indexAt(event: ReactPointerEvent<SVGSVGElement>): number | null {
    const rect = svgRef.current?.getBoundingClientRect()
    if (!rect || rect.width === 0) return null
    const x = ((event.clientX - rect.left) / rect.width) * W
    const index = Math.floor(x / slot)
    return index >= 0 && index < points.length ? index : null
  }

  return (
    <div className="trend-cell">
      <div className="trend-head">
        <span className="trend-label">{meta.label}</span>
        <span className="trend-latest tnum">
          {shown === null ? '–' : `${shown.toFixed(scale.digits)}${scale.suffix}`}
        </span>
      </div>
      <p className={`trend-note tone-${active ? 'flat' : direction.tone}`}>
        {active
          ? active.bucket.longLabel
          : `${direction.text} · best ${best.toFixed(scale.digits)}${scale.suffix}`}
      </p>
      <svg
        ref={svgRef}
        viewBox={`0 0 ${W} ${H}`}
        width="100%"
        height={H}
        className="trend-chart"
        role="img"
        aria-label={`${meta.label} across ${points.length} ${groupLabel.toLowerCase()} points: ${present
          .map((v) => v.toFixed(scale.digits))
          .join(', ')}`}
        onPointerMove={(event) => onHover(indexAt(event))}
        onPointerDown={(event) => onHover(indexAt(event))}
      >
        <line x1={0} x2={W} y1={zeroY} y2={zeroY} className="axis" />

        {points.map((point, i) => {
          const isActive = hover === i
          if (point.value === null) {
            // Gaps still get a hit target, so hovering one reads its date
            // rather than silently doing nothing.
            return (
              <rect
                key={i}
                x={i * slot}
                y={0}
                width={slot}
                height={H}
                fill="transparent"
              />
            )
          }
          const valueY = H - ((point.value - lo) / span) * H
          const highlighted =
            isActive || (hover === null && i === points.length - 1)
          return (
            <g key={i}>
              {isActive && (
                <rect
                  x={i * slot}
                  y={0}
                  width={slot}
                  height={H}
                  className="trend-hover-band"
                />
              )}
              <rect
                x={i * slot + (slot - barW) / 2}
                y={Math.min(zeroY, valueY)}
                width={barW}
                height={Math.max(2, Math.abs(zeroY - valueY))}
                rx={2}
                className={highlighted ? 'trend-bar' : 'trend-bar-dim'}
              />
            </g>
          )
        })}
      </svg>
    </div>
  )
}

function TrendTable({
  buckets,
  metrics,
  keys,
}: {
  buckets: Bucket[]
  metrics: Record<string, TrendMetric>
  keys: string[]
}) {
  return (
    <DataTable
      caption="Every trend metric, oldest first."
      columns={[
        { key: 'period', label: 'Period' },
        { key: 'count', label: 'Flights', align: 'right' },
        ...keys.map((key) => ({
          key,
          label: metrics[key].label,
          align: 'right' as const,
        })),
      ]}
      rows={buckets.map((bucket) => {
        const row: Record<string, string | number> = {
          period: bucket.longLabel,
          count: bucket.count,
        }
        for (const key of keys) {
          const scale = scaleFor(metrics[key])
          const raw = bucket.values[key]
          row[key] =
            raw === null
              ? '–'
              : `${(raw * scale.factor).toFixed(scale.digits)}${scale.suffix}`
        }
        return row
      })}
    />
  )
}

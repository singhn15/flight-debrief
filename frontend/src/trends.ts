/** Filtering and grouping for the trends view.
 *
 * Kept out of the component so the date maths can be tested directly —
 * week boundaries and month rollovers are exactly the kind of thing that
 * looks right on one dataset and is wrong on the next.
 */
import type { TrendMetric, Trends as TrendsData } from './api'

export type RangeKey = 'all' | '30d' | '90d' | '365d' | 'custom'
export type GroupKey = 'flight' | 'week' | 'month'

export const RANGES: { key: RangeKey; label: string; days: number | null }[] = [
  { key: 'all', label: 'All time', days: null },
  { key: '30d', label: '30 days', days: 30 },
  { key: '90d', label: '90 days', days: 90 },
  { key: '365d', label: '12 months', days: 365 },
  { key: 'custom', label: 'Custom', days: null },
]

export const GROUPS: { key: GroupKey; label: string }[] = [
  { key: 'flight', label: 'Per flight' },
  { key: 'week', label: 'Weekly' },
  { key: 'month', label: 'Monthly' },
]

export interface Bucket {
  /** Sort key, also the bucket's identity. */
  key: string
  /** Short label for the axis. */
  label: string
  /** Longer label for the tooltip and the table. */
  longLabel: string
  /** How many flights went into this bucket. */
  count: number
  /** Mean of each metric over the bucket, null where no flight had one. */
  values: Record<string, number | null>
  /** The single flight's id, when the bucket is one flight. */
  flightId?: number
}

/** 'YYYY-MM-DD' -> Date at local midnight. Parsing the string directly
 *  avoids the UTC shift that `new Date('2026-12-09')` applies, which can
 *  move a flight into the previous day. */
export function parseDate(iso: string): Date {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, (m ?? 1) - 1, d ?? 1)
}

/** Monday of the week containing `date`. */
export function startOfWeek(date: Date): Date {
  const out = new Date(date.getFullYear(), date.getMonth(), date.getDate())
  // getDay(): 0 = Sunday. Shift so Monday is the first day.
  const offset = (out.getDay() + 6) % 7
  out.setDate(out.getDate() - offset)
  return out
}

function iso(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

function shortLabel(date: Date): string {
  return date.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

/** Which flights fall inside the selected range. */
export function filterByRange(
  flights: TrendsData['flights'],
  range: RangeKey,
  custom: { from: string; to: string },
): TrendsData['flights'] {
  const dated = flights.filter((f) => typeof f.flight_date === 'string')

  if (range === 'custom') {
    const from = custom.from ? parseDate(custom.from).getTime() : -Infinity
    const to = custom.to ? parseDate(custom.to).getTime() : Infinity
    return dated.filter((f) => {
      const t = parseDate(f.flight_date as string).getTime()
      return t >= from && t <= to
    })
  }

  const days = RANGES.find((r) => r.key === range)?.days
  if (!days) return dated

  // Relative to the most recent flight rather than to today: a logbook
  // that has been idle for a month should still show its last 30 days of
  // flying instead of going blank.
  const latest = dated.reduce(
    (acc, f) => Math.max(acc, parseDate(f.flight_date as string).getTime()),
    -Infinity,
  )
  if (!Number.isFinite(latest)) return dated
  const cutoff = latest - days * 86400_000
  return dated.filter(
    (f) => parseDate(f.flight_date as string).getTime() >= cutoff,
  )
}

/** Group flights into buckets, averaging each metric within one.
 *
 * The mean, not the total: these metrics describe what a typical flight
 * looked like, and a weekly total of "achieved glide ratio" is meaningless
 * while a weekly mean is exactly the point — it averages out the weather
 * that dominates any single day.
 */
export function groupFlights(
  flights: TrendsData['flights'],
  group: GroupKey,
  metrics: Record<string, TrendMetric>,
): Bucket[] {
  const keys = Object.keys(metrics)

  if (group === 'flight') {
    return flights.map((f) => {
      const date = parseDate(f.flight_date as string)
      const values: Record<string, number | null> = {}
      for (const key of keys) {
        const raw = f[key]
        values[key] = typeof raw === 'number' ? raw : null
      }
      return {
        key: `${f.flight_date}-${f.id}`,
        label: shortLabel(date),
        longLabel: date.toLocaleDateString(undefined, {
          day: 'numeric',
          month: 'short',
          year: 'numeric',
        }),
        count: 1,
        values,
        flightId: f.id,
      }
    })
  }

  const byBucket = new Map<string, typeof flights>()
  for (const f of flights) {
    const date = parseDate(f.flight_date as string)
    const bucketKey =
      group === 'week'
        ? iso(startOfWeek(date))
        : `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`
    const existing = byBucket.get(bucketKey)
    if (existing) existing.push(f)
    else byBucket.set(bucketKey, [f])
  }

  return [...byBucket.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([bucketKey, group_]) => {
      const values: Record<string, number | null> = {}
      for (const key of keys) {
        const present = group_
          .map((f) => f[key])
          .filter((v): v is number => typeof v === 'number')
        values[key] = present.length
          ? present.reduce((a, b) => a + b, 0) / present.length
          : null
      }

      const start =
        group === 'week'
          ? parseDate(bucketKey)
          : parseDate(`${bucketKey}-01`)

      return {
        key: bucketKey,
        label:
          group === 'week'
            ? shortLabel(start)
            : start.toLocaleDateString(undefined, { month: 'short' }),
        longLabel:
          group === 'week'
            ? `Week of ${shortLabel(start)} · ${group_.length} flight${group_.length === 1 ? '' : 's'}`
            : `${start.toLocaleDateString(undefined, { month: 'long', year: 'numeric' })} · ${group_.length} flight${group_.length === 1 ? '' : 's'}`,
        count: group_.length,
        values,
      }
    })
}

/** Two-sided 95% critical value of Student's t, by degrees of freedom.
 *
 * The small-sample end is what matters here: with three monthly averages
 * there is one degree of freedom and the bar is t = 12.7, which almost
 * nothing clears. That is the correct answer — three points cannot
 * establish a trend, however neatly they line up.
 */
function criticalT(df: number): number {
  const table: Record<number, number> = {
    1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45,
    7: 2.36, 8: 2.31, 9: 2.26, 10: 2.23, 12: 2.18, 15: 2.13,
    20: 2.09, 25: 2.06, 30: 2.04, 40: 2.02, 60: 2.00,
  }
  if (table[df]) return table[df]
  const keys = Object.keys(table).map(Number).sort((a, b) => a - b)
  const above = keys.find((k) => k > df)
  return above ? table[above] : 1.96
}

/** Describe a trend only when the slope is distinguishable from noise.
 *
 * Compares the least-squares slope against its own standard error — a
 * t-test — rather than against the spread of the values. The earlier
 * version used the spread, which is too easy to clear when there are few
 * points: three monthly averages would read as "improving" on almost any
 * data, which is exactly the kind of flattering nonsense this tool should
 * not produce.
 */
export function trendDirection(
  values: number[],
  better: 'higher' | 'lower',
): { text: string; tone: 'good' | 'bad' | 'flat' } {
  const n = values.length
  if (n < 3) return { text: 'too few points', tone: 'flat' }

  const meanX = (n - 1) / 2
  const meanY = values.reduce((a, b) => a + b, 0) / n
  let sxy = 0
  let sxx = 0
  for (let i = 0; i < n; i++) {
    sxy += (i - meanX) * (values[i] - meanY)
    sxx += (i - meanX) ** 2
  }
  if (sxx === 0) return { text: 'no clear trend', tone: 'flat' }

  const slope = sxy / sxx
  let sse = 0
  for (let i = 0; i < n; i++) {
    sse += (values[i] - (meanY + slope * (i - meanX))) ** 2
  }

  const df = n - 2
  // A perfect fit has no residual scatter, so the slope is as certain as
  // the data allows; treat it as significant rather than dividing by zero.
  const t =
    sse === 0
      ? Number.POSITIVE_INFINITY * Math.sign(slope)
      : slope / Math.sqrt(sse / df / sxx)

  if (!Number.isFinite(t) && slope === 0) {
    return { text: 'no clear trend', tone: 'flat' }
  }
  if (Math.abs(t) < criticalT(df)) {
    return {
      text: n < 6 ? 'not enough flights yet' : 'no clear trend',
      tone: 'flat',
    }
  }

  const improving = (slope > 0) === (better === 'higher')
  return {
    text: `${slope > 0 ? '↑' : '↓'} ${improving ? 'improving' : 'declining'}`,
    tone: improving ? 'good' : 'bad',
  }
}

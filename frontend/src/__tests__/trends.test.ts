/** Filtering and grouping for the trends view.
 *
 * Date maths is where this kind of code goes wrong quietly: a week that
 * starts on the wrong day, a month boundary that drops a flight, a
 * timezone shift that moves a morning flight to the previous day. These
 * are checked directly rather than through the component.
 */
import { describe, expect, it } from 'vitest'

import type { TrendMetric, Trends as TrendsData } from '../api'
import {
  type GroupKey,
  filterByRange,
  groupFlights,
  parseDate,
  startOfWeek,
  trendDirection,
} from '../trends'

const METRICS: Record<string, TrendMetric> = {
  airtime_s: { label: 'Airtime', unit: 'min', better: 'higher', digits: 0 },
  achieved_glide_ratio: {
    label: 'Achieved glide ratio',
    unit: '',
    better: 'higher',
    digits: 2,
  },
}

type Flight = TrendsData['flights'][number]

function flight(
  id: number,
  date: string,
  airtime: number | null = 1800,
  glide: number | null = 8,
): Flight {
  return {
    id,
    source_file: `f${id}.igc`,
    flight_date: date,
    launch_time_local: '12:00:00',
    airtime_s: airtime,
    achieved_glide_ratio: glide,
  } as Flight
}

function group(flights: Flight[], key: GroupKey) {
  return groupFlights(flights, key, METRICS)
}

// --- date handling ------------------------------------------------------

describe('date parsing', () => {
  it('reads an ISO date as a local day, not a UTC instant', () => {
    // `new Date('2026-12-09')` is midnight UTC, which is the 8th in any
    // western timezone — enough to file a morning flight under the wrong
    // day, and the wrong week.
    const d = parseDate('2026-12-09')
    expect(d.getFullYear()).toBe(2026)
    expect(d.getMonth()).toBe(11)
    expect(d.getDate()).toBe(9)
  })

  it('starts weeks on Monday', () => {
    // 2026-12-09 is a Wednesday; its week starts Monday the 7th.
    expect(startOfWeek(parseDate('2026-12-09')).getDate()).toBe(7)
    // A Monday is its own week start.
    expect(startOfWeek(parseDate('2026-12-07')).getDate()).toBe(7)
    // A Sunday belongs to the week that began the previous Monday.
    expect(startOfWeek(parseDate('2026-12-13')).getDate()).toBe(7)
  })

  it('handles a week spanning a month boundary', () => {
    // 2026-12-01 is a Tuesday, so its week starts in November.
    const start = startOfWeek(parseDate('2026-12-01'))
    expect(start.getMonth()).toBe(10)
    expect(start.getDate()).toBe(30)
  })
})

// --- range filter -------------------------------------------------------

describe('range filter', () => {
  const flights = [
    flight(1, '2026-05-08'),
    flight(2, '2026-11-10'),
    flight(3, '2026-12-01'),
    flight(4, '2026-12-09'),
  ]

  it('keeps everything on all time', () => {
    expect(filterByRange(flights, 'all', { from: '', to: '' })).toHaveLength(4)
  })

  it('measures the window from the latest flight, not from today', () => {
    // A logbook idle for months should still show its last 30 days of
    // flying rather than going blank. Latest here is 9 Dec, so the window
    // reaches back to 9 Nov and keeps the 10 Nov flight.
    const kept = filterByRange(flights, '30d', { from: '', to: '' })
    expect(kept.map((f) => f.id)).toEqual([2, 3, 4])
  })

  it('excludes a flight just outside the window', () => {
    const kept = filterByRange(
      [flight(1, '2026-11-08'), flight(2, '2026-11-10'), flight(3, '2026-12-09')],
      '30d',
      { from: '', to: '' },
    )
    // 8 Nov is 31 days before 9 Dec; 10 Nov is 29.
    expect(kept.map((f) => f.id)).toEqual([2, 3])
  })

  it('applies a custom range inclusively at both ends', () => {
    const kept = filterByRange(flights, 'custom', {
      from: '2026-11-10',
      to: '2026-12-01',
    })
    expect(kept.map((f) => f.id)).toEqual([2, 3])
  })

  it('treats an open-ended custom range as unbounded on that side', () => {
    expect(
      filterByRange(flights, 'custom', { from: '2026-12-01', to: '' }).map(
        (f) => f.id,
      ),
    ).toEqual([3, 4])
    expect(
      filterByRange(flights, 'custom', { from: '', to: '2026-05-08' }).map(
        (f) => f.id,
      ),
    ).toEqual([1])
  })

  it('drops flights with no date rather than guessing one', () => {
    const undated = { ...flight(5, '2026-12-09'), flight_date: null } as Flight
    expect(filterByRange([...flights, undated], 'all', { from: '', to: '' }))
      .toHaveLength(4)
  })
})

// --- grouping -----------------------------------------------------------

describe('grouping', () => {
  it('per flight keeps one bucket per flight, in order', () => {
    const buckets = group(
      [flight(1, '2026-12-01'), flight(2, '2026-12-09')],
      'flight',
    )
    expect(buckets).toHaveLength(2)
    expect(buckets[0].count).toBe(1)
    expect(buckets[0].flightId).toBe(1)
  })

  it('weekly collapses flights in the same week into one bucket', () => {
    // Mon 7th, Wed 9th, Sun 13th are one week; Mon 14th starts the next.
    const buckets = group(
      [
        flight(1, '2026-12-07'),
        flight(2, '2026-12-09'),
        flight(3, '2026-12-13'),
        flight(4, '2026-12-14'),
      ],
      'week',
    )
    expect(buckets).toHaveLength(2)
    expect(buckets[0].count).toBe(3)
    expect(buckets[1].count).toBe(1)
  })

  it('monthly collapses by calendar month', () => {
    const buckets = group(
      [
        flight(1, '2026-11-10'),
        flight(2, '2026-11-30'),
        flight(3, '2026-12-01'),
      ],
      'month',
    )
    expect(buckets).toHaveLength(2)
    expect(buckets.map((b) => b.count)).toEqual([2, 1])
  })

  it('averages within a bucket rather than summing', () => {
    // A weekly *total* glide ratio would be meaningless; the mean is the
    // whole point of grouping.
    const buckets = group(
      [
        flight(1, '2026-12-07', 1200, 7),
        flight(2, '2026-12-09', 2400, 9),
      ],
      'week',
    )
    expect(buckets[0].values.airtime_s).toBe(1800)
    expect(buckets[0].values.achieved_glide_ratio).toBe(8)
  })

  it('averages only the flights that have the metric', () => {
    const buckets = group(
      [
        flight(1, '2026-12-07', 1200, null),
        flight(2, '2026-12-09', 2400, 9),
      ],
      'week',
    )
    // One flight had no glide ratio; the mean must not treat it as zero.
    expect(buckets[0].values.achieved_glide_ratio).toBe(9)
  })

  it('reports null, not zero, when no flight in a bucket had the metric', () => {
    const buckets = group([flight(1, '2026-12-07', 1200, null)], 'week')
    expect(buckets[0].values.achieved_glide_ratio).toBeNull()
  })

  it('returns buckets oldest first whatever order the input arrives in', () => {
    const buckets = group(
      [flight(3, '2026-12-01'), flight(1, '2026-05-08'), flight(2, '2026-11-10')],
      'month',
    )
    expect(buckets.map((b) => b.key)).toEqual(['2026-05', '2026-11', '2026-12'])
  })

  it('labels a bucket with how many flights it holds', () => {
    const buckets = group(
      [flight(1, '2026-12-07'), flight(2, '2026-12-09')],
      'week',
    )
    expect(buckets[0].longLabel).toMatch(/2 flights/)
    const single = group([flight(1, '2026-12-07')], 'week')
    expect(single[0].longLabel).toMatch(/1 flight(?!s)/)
  })

  it('handles an empty set', () => {
    expect(group([], 'week')).toEqual([])
    expect(group([], 'flight')).toEqual([])
  })
})

// --- trend direction ----------------------------------------------------

describe('trend direction', () => {
  it('needs more than two points', () => {
    expect(trendDirection([1, 5], 'higher').text).toBe('too few points')
  })

  it('does not claim a trend when the change is inside the noise', () => {
    expect(trendDirection([43, 12, 28, 96, 18], 'higher').text).toBe(
      'not enough flights yet',
    )
  })

  it('refuses to call a trend from three points', () => {
    // The bug this replaced: with three monthly averages the old
    // spread-based test called almost anything "improving". One degree of
    // freedom needs t = 12.7, which a gentle slope never reaches.
    expect(trendDirection([33, 33, 38], 'higher').text).toBe(
      'not enough flights yet',
    )
    expect(trendDirection([7.41, 8.19, 8.52], 'higher').text).toBe(
      'not enough flights yet',
    )
  })

  it('reads a clear rise over many points against what counts as better', () => {
    const glide = [
      8.32, 6.69, 6.5, 7.48, 7.48, 7.89, 7.48, 6.98, 8.82, 7.79, 8.21, 8.55,
      7.79, 8.03, 7.97, 7.25, 8.68, 9.05, 8.74, 8.73, 8.04, 10.06, 8.36, 8.1,
      7.99, 7.84, 9.03, 8.69,
    ]
    expect(trendDirection(glide, 'higher')).toEqual({
      text: '↑ improving',
      tone: 'good',
    })
    expect(trendDirection(glide, 'lower')).toEqual({
      text: '↑ declining',
      tone: 'bad',
    })
  })

  it('finds no trend in a noisy series however long', () => {
    const airtime = [
      26, 48, 20, 22, 28, 16, 70, 11, 43, 12, 28, 96, 18, 18, 42, 23, 22, 21,
      20, 16, 29, 93, 42, 35, 23, 23, 50, 41,
    ]
    expect(trendDirection(airtime, 'higher').text).toBe('no clear trend')
  })

  it('reads a clear fall', () => {
    const falling = [50, 44, 41, 36, 30, 26, 19, 14, 11, 5]
    expect(trendDirection(falling, 'higher').text).toBe('↓ declining')
    expect(trendDirection(falling, 'lower').text).toBe('↓ improving')
  })

  it('calls a flat series no trend rather than dividing by zero', () => {
    expect(trendDirection([5, 5, 5, 5, 5, 5], 'higher').text).toBe(
      'no clear trend',
    )
  })

  it('distinguishes "not yet" from "no"', () => {
    // Below six points the message should invite more flying rather than
    // imply the metric is flat.
    expect(trendDirection([1, 3, 2, 4], 'higher').text).toBe(
      'not enough flights yet',
    )
    expect(trendDirection([1, 3, 2, 4, 3, 5, 4, 6], 'higher').text).not.toBe(
      'not enough flights yet',
    )
  })
})

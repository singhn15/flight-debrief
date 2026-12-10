/** All stored flights, newest first. */
import { useEffect, useMemo, useState } from 'react'
import { api, errorMessage, type FlightSummary } from '../api'
import { Card, Empty, ErrorNote, Spinner, Stat, StatGrid } from '../components/ui'
import {
  km,
  metres,
  minutes,
  num,
  percent,
  shortDate,
  hhmm,
  DASH,
} from '../format'

type SortKey = keyof FlightSummary
type SortDir = 'asc' | 'desc'

const COLUMNS: {
  key: SortKey
  label: string
  align?: 'right'
  render: (f: FlightSummary) => string
}[] = [
  { key: 'flight_date', label: 'Date', render: (f) => shortDate(f.flight_date) },
  {
    key: 'launch_time_local',
    label: 'Launch',
    render: (f) => hhmm(f.launch_time_local),
  },
  {
    key: 'airtime_s',
    label: 'Airtime',
    align: 'right',
    render: (f) => minutes(f.airtime_s, 1),
  },
  {
    key: 'max_alt_above_launch_m',
    label: 'Above launch',
    align: 'right',
    render: (f) => metres(f.max_alt_above_launch_m),
  },
  {
    key: 'total_climb_m',
    label: 'Total climb',
    align: 'right',
    render: (f) => metres(f.total_climb_m),
  },
  {
    key: 'track_length_m',
    label: 'Track',
    align: 'right',
    render: (f) => km(f.track_length_m),
  },
  {
    key: 'achieved_glide_ratio',
    label: 'Glide',
    align: 'right',
    render: (f) => num(f.achieved_glide_ratio, 1),
  },
  {
    key: 'share_of_turns_gaining',
    label: 'Turns gained',
    align: 'right',
    render: (f) => percent(f.share_of_turns_gaining),
  },
  {
    key: 'conversion_rate',
    label: 'Lift converted',
    align: 'right',
    render: (f) => percent(f.conversion_rate),
  },
  // How many evidence-linked flags fired. A count rather than the flags
  // themselves: the column's job is to say whether the detail page has
  // something to read, and the observation only means anything next to the
  // seconds it cites. Null — a flight imported before flags existed — falls
  // through to the dash, because "not measured" is not "none".
  {
    key: 'n_flags',
    label: 'Flags',
    align: 'right',
    render: (f) => (f.n_flags === null ? '' : String(f.n_flags)),
  },
]

export function FlightList({
  onOpen,
}: {
  onOpen: (id: number) => void
}) {
  const [flights, setFlights] = useState<FlightSummary[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [importing, setImporting] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [sort, setSort] = useState<{ key: SortKey; dir: SortDir }>({
    key: 'flight_date',
    dir: 'desc',
  })

  async function load() {
    try {
      const loaded = await api.flights()
      setFlights(loaded)
      setError(null)
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  useEffect(() => {
    void load()
  }, [])

  async function runImport() {
    setImporting(true)
    setNotice(null)
    try {
      const result = await api.importFlights()
      const created = result.imported.filter((row) => row.created).length
      const updated = result.imported.length - created
      const parts = []
      if (created) parts.push(`${created} new`)
      if (updated) parts.push(`${updated} already stored`)
      if (result.failed.length) parts.push(`${result.failed.length} failed`)
      setNotice(parts.length ? `Scan complete: ${parts.join(', ')}.` : 'No IGC files found.')
      await load()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setImporting(false)
    }
  }

  const sorted = useMemo(() => {
    if (!flights) return null
    const rows = [...flights]
    rows.sort((a, b) => {
      const av = a[sort.key]
      const bv = b[sort.key]
      // Nulls always sort last, whichever direction — a missing metric is
      // not a small one.
      if (av === null || av === undefined) return 1
      if (bv === null || bv === undefined) return -1
      const cmp = typeof av === 'number' && typeof bv === 'number'
        ? av - bv
        : String(av).localeCompare(String(bv))
      return sort.dir === 'asc' ? cmp : -cmp
    })
    return rows
  }, [flights, sort])

  const totals = useMemo(() => {
    if (!flights || flights.length === 0) return null
    const sum = (pick: (f: FlightSummary) => number | null) =>
      flights.reduce((acc, f) => acc + (pick(f) ?? 0), 0)
    const best = flights.reduce(
      (acc, f) => ((f.airtime_s ?? 0) > (acc.airtime_s ?? 0) ? f : acc),
      flights[0],
    )
    return {
      count: flights.length,
      airtime: sum((f) => f.airtime_s),
      climb: sum((f) => f.total_climb_m),
      distance: sum((f) => f.track_length_m),
      best,
    }
  }, [flights])

  if (error && !flights) {
    return (
      <ErrorNote
        title="Could not load flights"
        detail={error}
        action={
          <button className="btn" onClick={() => void load()}>
            Try again
          </button>
        }
      />
    )
  }

  if (!sorted) return <Spinner label="Loading flights" />

  if (sorted.length === 0) {
    return (
      <Empty
        title="No flights stored yet"
        detail="Scan the IGC folder to analyse and import your logs."
        action={
          <button
            className="btn btn-primary"
            onClick={() => void runImport()}
            disabled={importing}
            style={{ marginTop: 12 }}
          >
            {importing ? 'Scanning…' : 'Scan IGC folder'}
          </button>
        }
      />
    )
  }

  return (
    <>
      {totals && (
        <Card title="Logbook">
          <StatGrid>
            <Stat label="Flights" value={totals.count} />
            <Stat
              label="Total airtime"
              value={minutes(totals.airtime, 0)}
              hint={`${(totals.airtime / 3600).toFixed(1)} hours`}
            />
            <Stat label="Total climb" value={metres(totals.climb)} />
            <Stat label="Distance flown" value={km(totals.distance, 1)} />
            <Stat
              label="Longest flight"
              value={minutes(totals.best.airtime_s, 0)}
              hint={shortDate(totals.best.flight_date)}
            />
          </StatGrid>
        </Card>
      )}

      <Card
        title="Flights"
        subtitle={notice ?? undefined}
        actions={
          <button
            className="btn"
            onClick={() => void runImport()}
            disabled={importing}
          >
            {importing ? 'Scanning…' : 'Scan for new flights'}
          </button>
        }
      >
        {error && <ErrorNote detail={error} />}
        <div className="table-scroll">
          <table className="data-table flight-table">
            <thead>
              <tr>
                {COLUMNS.map((column) => {
                  const active = sort.key === column.key
                  return (
                    <th
                      key={String(column.key)}
                      scope="col"
                      style={{ textAlign: column.align ?? 'left' }}
                      aria-sort={
                        active
                          ? sort.dir === 'asc'
                            ? 'ascending'
                            : 'descending'
                          : 'none'
                      }
                    >
                      <button
                        className="sort-btn"
                        onClick={() =>
                          setSort((prev) =>
                            prev.key === column.key
                              ? { key: column.key, dir: prev.dir === 'asc' ? 'desc' : 'asc' }
                              : { key: column.key, dir: 'desc' },
                          )
                        }
                      >
                        {column.label}
                        <span aria-hidden="true">
                          {active ? (sort.dir === 'asc' ? ' ↑' : ' ↓') : ''}
                        </span>
                      </button>
                    </th>
                  )
                })}
              </tr>
            </thead>
            <tbody>
              {sorted.map((flight) => (
                <tr
                  key={flight.id}
                  className="row-clickable"
                  onClick={() => onOpen(flight.id)}
                  tabIndex={0}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault()
                      onOpen(flight.id)
                    }
                  }}
                >
                  {COLUMNS.map((column) => (
                    <td
                      key={String(column.key)}
                      className={column.align === 'right' ? 'tnum' : undefined}
                      style={{ textAlign: column.align ?? 'left' }}
                    >
                      {column.render(flight) || DASH}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  )
}

/** Component tests against real captured API responses.
 *
 * The fixtures in ./fixtures are verbatim responses from the running
 * backend, so these catch the mismatches a type declaration cannot: a field
 * the API actually returns as null, an empty array where the UI assumed at
 * least one row, a chart that divides by a zero range.
 *
 * Two flights are covered deliberately — a long thermic flight, and the
 * 11 Nov sledder which has zero worked lift, zero turns that gained, and no
 * thermals at all. The sledder is where the "no data" paths get exercised.
 */
import { render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import { Barograph } from '../components/Barograph'
import { LiftOpportunities } from '../components/LiftOpportunities'
import { FlightList } from '../pages/FlightList'
import { FlightDetail } from '../pages/FlightDetail'
import { Trends } from '../pages/Trends'
import type { FlightDetail as Detail, FlightSeries, FlightSummary, Trends as TrendsData } from '../api'

import flights from './fixtures/flights.json'
import flightDetail from './fixtures/flight-detail.json'
import flightSledder from './fixtures/flight-sledder.json'
import series from './fixtures/series.json'
import seriesSledder from './fixtures/series-sledder.json'
import trends from './fixtures/trends.json'

const FLIGHTS = flights as unknown as FlightSummary[]
const DETAIL = flightDetail as unknown as Detail
const SLEDDER = flightSledder as unknown as Detail
const SERIES = series as unknown as FlightSeries
const SERIES_SLEDDER = seriesSledder as unknown as FlightSeries
const TRENDS = trends as unknown as TrendsData

/** Route /api/* to the captured fixtures. */
function mockApi(overrides: Record<string, unknown> = {}) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      const routes: Record<string, unknown> = {
        '/api/flights': FLIGHTS,
        '/api/flights/4': DETAIL,
        '/api/flights/2': SLEDDER,
        '/api/trends': TRENDS,
        '/api/health': { status: 'ok', flights: 5, db: 'x', igc_dir: 'y' },
        ...overrides,
      }
      for (const [path, body] of Object.entries(routes)) {
        if (url === path) {
          return new Response(JSON.stringify(body), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
      }
      if (url.startsWith('/api/flights/4/series')) {
        return new Response(JSON.stringify(SERIES), { status: 200 })
      }
      if (url.startsWith('/api/flights/2/series')) {
        return new Response(JSON.stringify(SERIES_SLEDDER), { status: 200 })
      }
      return new Response(JSON.stringify({ detail: `unmocked ${url}` }), {
        status: 404,
      })
    }),
  )
}

beforeEach(() => {
  mockApi()
  window.location.hash = ''
})

// --- flight list -------------------------------------------------------

describe('flight list', () => {
  it('renders every stored flight', async () => {
    render(<FlightList onOpen={() => {}} />)
    await waitFor(() => expect(screen.getByRole('table')).toBeTruthy())
    const table = screen.getByRole('table')
    // One header row plus one row per flight.
    expect(within(table).getAllByRole('row')).toHaveLength(FLIGHTS.length + 1)
  })

  it('shows logbook totals', async () => {
    render(<FlightList onOpen={() => {}} />)
    await waitFor(() => expect(screen.getByText('Logbook')).toBeTruthy())
    expect(screen.getByText('Total airtime')).toBeTruthy()
    expect(screen.getByText('Longest flight')).toBeTruthy()
  })

  it('opens a flight when its row is clicked', async () => {
    const onOpen = vi.fn()
    render(<FlightList onOpen={onOpen} />)
    await waitFor(() => expect(screen.getByRole('table')).toBeTruthy())
    const rows = within(screen.getByRole('table')).getAllByRole('row')
    rows[1].click()
    expect(onOpen).toHaveBeenCalledWith(expect.any(Number))
  })

  it('offers a scan when there are no flights', async () => {
    mockApi({ '/api/flights': [] })
    render(<FlightList onOpen={() => {}} />)
    await waitFor(() =>
      expect(screen.getByText('No flights stored yet')).toBeTruthy(),
    )
    expect(screen.getByRole('button', { name: /scan igc folder/i })).toBeTruthy()
  })

  it('surfaces a load failure with a retry', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(JSON.stringify({ detail: 'database is locked' }), {
            status: 500,
          }),
      ),
    )
    render(<FlightList onOpen={() => {}} />)
    await waitFor(() =>
      expect(screen.getByText('Could not load flights')).toBeTruthy(),
    )
    expect(screen.getByText('database is locked')).toBeTruthy()
    expect(screen.getByRole('button', { name: /try again/i })).toBeTruthy()
  })

  it('still shows an error when the response carries no message at all', async () => {
    // A bare failure with no statusText and no JSON body. An empty message
    // here is falsy, which previously left the view spinning forever
    // instead of reporting the failure.
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('', { status: 500, statusText: '' })),
    )
    render(<FlightList onOpen={() => {}} />)
    await waitFor(() =>
      expect(screen.getByText('Could not load flights')).toBeTruthy(),
    )
    expect(screen.queryByText(/loading flights/i)).toBeNull()
  })
})

// --- flight detail -----------------------------------------------------

describe('flight detail', () => {
  it('renders the headline numbers for a thermic flight', async () => {
    render(<FlightDetail flightId={4} onBack={() => {}} />)
    await waitFor(() => expect(screen.getByText('The flight')).toBeTruthy())
    expect(screen.getByText('Airtime')).toBeTruthy()
    expect(screen.getByText('Achieved glide')).toBeTruthy()
    expect(screen.getByText(/Lift worked vs missed/i)).toBeTruthy()
  })

  it('shows the analysis caveats rather than hiding them', async () => {
    render(<FlightDetail flightId={4} onBack={() => {}} />)
    await waitFor(() => expect(screen.getByText(/read these first/i)).toBeTruthy())
    const warnings = DETAIL.analysis.warnings
    expect(warnings.length).toBeGreaterThan(0)
    expect(screen.getByText(warnings[0])).toBeTruthy()
  })

  it('renders the barograph and the track map', async () => {
    render(<FlightDetail flightId={4} onBack={() => {}} />)
    await waitFor(() =>
      expect(screen.getByText('Height against time')).toBeTruthy(),
    )
    await waitFor(() =>
      expect(screen.getByLabelText(/height against time/i)).toBeTruthy(),
    )
    expect(screen.getByLabelText(/ground track coloured by climb rate/i)).toBeTruthy()
  })

  it('renders a sledder with no thermals and no worked lift', async () => {
    render(<FlightDetail flightId={2} onBack={() => {}} />)
    await waitFor(() => expect(screen.getByText('The flight')).toBeTruthy())
    // The sledder genuinely converted nothing.
    expect(SLEDDER.analysis.opportunities.summary.n_worked).toBe(0)
    expect(SLEDDER.analysis.segments.thermals).toHaveLength(0)
    // No thermals card, since there is nothing to list.
    expect(screen.queryByText(/^Thermals \(/)).toBeNull()
  })

  it('keeps the summary usable when the charts cannot load', async () => {
    mockApi({})
    const originalFetch = globalThis.fetch
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/series')) {
          return new Response(
            JSON.stringify({ detail: 'the IGC file is no longer where it was' }),
            { status: 409 },
          )
        }
        return originalFetch(input)
      }),
    )
    render(<FlightDetail flightId={4} onBack={() => {}} />)
    await waitFor(() => expect(screen.getByText('The flight')).toBeTruthy())
    await waitFor(() =>
      expect(screen.getByText('Charts unavailable')).toBeTruthy(),
    )
    // The numbers are still there.
    expect(screen.getByText('Achieved glide')).toBeTruthy()
  })

  it('reports a flight that does not exist', async () => {
    render(<FlightDetail flightId={999} onBack={() => {}} />)
    await waitFor(() =>
      expect(screen.getByText('Could not load this flight')).toBeTruthy(),
    )
  })
})

// --- barograph ---------------------------------------------------------

describe('barograph', () => {
  const props = {
    series: SERIES,
    segments: DETAIL.analysis.segments,
    worked: DETAIL.analysis.opportunities.worked,
    missed: DETAIL.analysis.opportunities.missed,
  }

  it('draws one band per turn and per lift encounter', () => {
    const { container } = render(<Barograph {...props} />)
    const expected =
      props.segments.turns.length + props.worked.length + props.missed.length
    expect(container.querySelectorAll('.band')).toHaveLength(expected)
  })

  it('draws a single continuous altitude path', () => {
    const { container } = render(<Barograph {...props} />)
    const path = container.querySelector('.alt-line')
    expect(path).toBeTruthy()
    // One move command, then line commands for every remaining sample.
    const d = path!.getAttribute('d') ?? ''
    expect((d.match(/M/g) ?? []).length).toBe(1)
    expect((d.match(/L/g) ?? []).length).toBe(SERIES.elapsed_s.length - 1)
  })

  it('marks the launch height as a reference', () => {
    render(<Barograph {...props} />)
    expect(screen.getByText(/^launch \d+ m$/)).toBeTruthy()
  })

  it('survives a flight with no turns and no encounters', () => {
    const { container } = render(
      <Barograph
        series={SERIES_SLEDDER}
        segments={{ ...SLEDDER.analysis.segments, turns: [] }}
        worked={[]}
        missed={[]}
      />,
    )
    expect(container.querySelectorAll('.band')).toHaveLength(0)
    expect(container.querySelector('.alt-line')).toBeTruthy()
  })
})

// --- lift opportunities ------------------------------------------------

describe('lift opportunities', () => {
  it('shows both sides and the conversion rate', () => {
    render(
      <LiftOpportunities opportunities={DETAIL.analysis.opportunities} />,
    )
    expect(screen.getByText('Lift converted')).toBeTruthy()
    expect(screen.getByText('Gained from lift')).toBeTruthy()
    expect(screen.getByText('Left on the table')).toBeTruthy()
    const summary = DETAIL.analysis.opportunities.summary
    expect(
      screen.getByRole('button', { name: new RegExp(`worked \\(${summary.n_worked}\\)`, 'i') }),
    ).toBeTruthy()
  })

  it('labels the conversion bar for screen readers', () => {
    render(
      <LiftOpportunities opportunities={DETAIL.analysis.opportunities} />,
    )
    expect(
      screen.getByLabelText(/lift encounters worked, .* flown through/i),
    ).toBeTruthy()
  })

  it('explains itself when no lift was touched', () => {
    render(
      <LiftOpportunities
        opportunities={{
          summary: {
            n_worked: 0,
            n_missed: 0,
            height_gained_worked_m: 0,
            height_missed_estimate_m: 0,
            conversion_rate: null,
            biggest_missed_score: 0,
            n_repeat_patches: 0,
          },
          baseline_sink_ms: -1,
          worked: [],
          missed: [],
          repeat_patches: [],
        }}
      />,
    )
    expect(screen.getByText(/no lift encounters clearing/i)).toBeTruthy()
  })
})

// --- trends ------------------------------------------------------------

describe('trends', () => {
  it('renders one facet per metric', async () => {
    const { container } = render(<Trends />)
    await waitFor(() => expect(screen.getByText('Across flights')).toBeTruthy())
    expect(container.querySelectorAll('.trend-cell')).toHaveLength(
      Object.keys(TRENDS.metrics).length,
    )
  })

  it('does not claim a trend on noisy data', async () => {
    render(<Trends />)
    await waitFor(() => expect(screen.getByText('Across flights')).toBeTruthy())
    // Five scattered flights: most metrics must read as no clear trend.
    expect(screen.getAllByText(/no clear trend/).length).toBeGreaterThan(3)
  })

  it('offers a table view of the same numbers', async () => {
    render(<Trends />)
    await waitFor(() => expect(screen.getByText('Across flights')).toBeTruthy())
    screen.getByRole('button', { name: 'Table' }).click()
    await waitFor(() => expect(screen.getByRole('table')).toBeTruthy())
  })

  it('handles an empty database', async () => {
    mockApi({ '/api/trends': { metrics: TRENDS.metrics, flights: [] } })
    render(<Trends />)
    await waitFor(() =>
      expect(screen.getByText('Nothing to trend yet')).toBeTruthy(),
    )
  })
})

// --- app shell ---------------------------------------------------------

describe('app shell', () => {
  it('renders the flight list by default', async () => {
    render(<App />)
    await waitFor(() => expect(screen.getByText('Logbook')).toBeTruthy())
  })

  it('routes to trends via the hash', async () => {
    window.location.hash = '#/trends'
    render(<App />)
    await waitFor(() => expect(screen.getByText('Across flights')).toBeTruthy())
  })

  it('routes to a flight via the hash', async () => {
    window.location.hash = '#/flights/4'
    render(<App />)
    await waitFor(() => expect(screen.getByText('The flight')).toBeTruthy())
  })

  it('offers all three theme choices', async () => {
    render(<App />)
    for (const label of ['Auto', 'Light', 'Dark']) {
      expect(screen.getByRole('button', { name: label })).toBeTruthy()
    }
  })

  it('stamps the chosen theme on the document', async () => {
    render(<App />)
    screen.getByRole('button', { name: 'Dark' }).click()
    await waitFor(() =>
      expect(document.documentElement.dataset.theme).toBe('dark'),
    )
    screen.getByRole('button', { name: 'Auto' }).click()
    await waitFor(() =>
      expect(document.documentElement.dataset.theme).toBeUndefined(),
    )
  })

  it('always shows the interpretation caveats', async () => {
    render(<App />)
    expect(screen.getByText(/ISA-referenced/)).toBeTruthy()
  })
})

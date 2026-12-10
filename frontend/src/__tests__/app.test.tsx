/** Component tests against real captured API responses.
 *
 * The fixtures in ./fixtures are verbatim responses from the running
 * backend, so these catch the mismatches a type declaration cannot: a field
 * the API actually returns as null, an empty array where the UI assumed at
 * least one row, a chart that divides by a zero range.
 *
 * Two flights are covered deliberately — a long thermic flight, and the
 * 9 Nov sledder which has zero worked lift, zero turns that gained, and no
 * thermals at all. The sledder is where the "no data" paths get exercised.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import { Barograph } from '../components/Barograph'
import { buildMap } from '../components/TrackMap'
import { LiftOpportunities } from '../components/LiftOpportunities'
import { FlightFlags } from '../components/FlightFlags'
import { FlightList } from '../pages/FlightList'
import { FlightDetail } from '../pages/FlightDetail'
import { Trends } from '../pages/Trends'
import { LiftMap } from '../pages/LiftMap'
import { Polar } from '../pages/Polar'
import type {
  FlightDetail as Detail,
  FlightSeries,
  FlightSummary,
  Heatmap as HeatmapData,
  Polar as PolarData,
  Trends as TrendsData,
} from '../api'

import flights from './fixtures/flights.json'
import flightDetail from './fixtures/flight-detail.json'
import flightSledder from './fixtures/flight-sledder.json'
import series from './fixtures/series.json'
import seriesSledder from './fixtures/series-sledder.json'
import trends from './fixtures/trends.json'
import heatmapFixture from './fixtures/heatmap.json'
import polarFixture from './fixtures/polar.json'

const FLIGHTS = flights as unknown as FlightSummary[]
const DETAIL = flightDetail as unknown as Detail
const SLEDDER = flightSledder as unknown as Detail
const SERIES = series as unknown as FlightSeries
const SERIES_SLEDDER = seriesSledder as unknown as FlightSeries
const TRENDS = trends as unknown as TrendsData
const HEATMAP = heatmapFixture as unknown as HeatmapData
const POLAR = polarFixture as unknown as PolarData

/** Route /api/* to the captured fixtures. */
function mockApi(overrides: Record<string, unknown> = {}) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      const routes: Record<string, unknown> = {
        '/api/flights': FLIGHTS,
        '/api/flights/12': DETAIL,
        '/api/flights/8': SLEDDER,
        '/api/trends': TRENDS,
        '/api/polar': POLAR,
        ...(url.startsWith('/api/heatmap') ? { [url]: HEATMAP } : {}),
        '/api/health': { status: 'ok', flights: FLIGHTS.length, db: 'x', igc_dir: 'y' },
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
      if (url.startsWith('/api/heatmap')) {
        return new Response(JSON.stringify(HEATMAP), { status: 200 })
      }
      if (url.startsWith('/api/flights/12/series')) {
        return new Response(JSON.stringify(SERIES), { status: 200 })
      }
      if (url.startsWith('/api/flights/8/series')) {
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
    render(<FlightDetail flightId={DETAIL.id} onBack={() => {}} />)
    await waitFor(() => expect(screen.getByText('The flight')).toBeTruthy())
    expect(screen.getByText('Airtime')).toBeTruthy()
    expect(screen.getByText('Achieved glide')).toBeTruthy()
    expect(screen.getByText(/Lift worked vs missed/i)).toBeTruthy()
  })

  it('shows the analysis caveats rather than hiding them', async () => {
    // The sledder's own caveat used to be "no circles, so no measurable
    // wind"; the per-circle fit measures it now, so the flight is clean
    // and there is nothing captured to assert against. The box itself
    // still has to render, so a warning is supplied here rather than
    // swapping the fixture flight for one that still carries one.
    const warned = {
      ...SLEDDER,
      analysis: {
        ...SLEDDER.analysis,
        warnings: ['Height above ground closes 60 m out at landing.'],
      },
    }
    mockApi({ '/api/flights/8': warned })

    render(<FlightDetail flightId={SLEDDER.id} onBack={() => {}} />)
    await waitFor(() => expect(screen.getByText(/read these first/i)).toBeTruthy())
    expect(
      screen.getByText('Height above ground closes 60 m out at landing.'),
    ).toBeTruthy()
  })

  it('shows no caveat box on a clean flight', async () => {
    // A long flight with a real barometer and well-measured wind has
    // nothing to warn about, and shouldn't manufacture something.
    expect(DETAIL.analysis.warnings).toHaveLength(0)
    render(<FlightDetail flightId={DETAIL.id} onBack={() => {}} />)
    await waitFor(() => expect(screen.getByText('The flight')).toBeTruthy())
    expect(screen.queryByText(/read these first/i)).toBeNull()
  })

  it('reports how close to the ground the flight came', async () => {
    expect(DETAIL.analysis.terrain.source).not.toBe('none')
    render(<FlightDetail flightId={DETAIL.id} onBack={() => {}} />)
    await waitFor(() => expect(screen.getByText('The flight')).toBeTruthy())
    expect(screen.getByText('Lowest above ground')).toBeTruthy()
    expect(screen.getByText(/peak \d+ m above terrain/)).toBeTruthy()
  })

  it('names the ground in the legend, never colour alone', async () => {
    render(<FlightDetail flightId={DETAIL.id} onBack={() => {}} />)
    await waitFor(() => expect(screen.getByText('Height against time')).toBeTruthy())
    const legend = document.querySelector('.legend') as HTMLElement
    expect(within(legend).getByText('Ground')).toBeTruthy()
  })

  it('renders the barograph', async () => {
    render(<FlightDetail flightId={DETAIL.id} onBack={() => {}} />)
    await waitFor(() =>
      expect(screen.getByText('Height against time')).toBeTruthy(),
    )
    await waitFor(() =>
      expect(screen.getByLabelText(/height against time/i)).toBeTruthy(),
    )
  })

  it('shows the track section, falling back gracefully without a map canvas', async () => {
    // jsdom has no layout, so Leaflet cannot draw here. The point of this
    // test is that the page survives that: either the map renders or its
    // fallback does, and the surrounding numbers are untouched either way.
    render(<FlightDetail flightId={DETAIL.id} onBack={() => {}} />)
    await waitFor(() => expect(screen.getByText('Ground track')).toBeTruthy())
    const map = screen.queryByLabelText(/ground track coloured by climb rate/i)
    const fallback = screen.queryByText(/map could not be drawn/i)
    expect(map ?? fallback).toBeTruthy()
    expect(screen.getByText('Achieved glide')).toBeTruthy()
  })

  it('renders a sledder with no thermals and no worked lift', async () => {
    render(<FlightDetail flightId={SLEDDER.id} onBack={() => {}} />)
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
    render(<FlightDetail flightId={DETAIL.id} onBack={() => {}} />)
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

  // --- terrain ---------------------------------------------------------

  it('defaults to the terrain view and fills in the ground', () => {
    expect(SERIES.terrain_source).not.toBe('none')
    const { container } = render(<Barograph {...props} />)

    expect(
      screen.getByRole('button', { name: 'Terrain' }).getAttribute('aria-pressed'),
    ).toBe('true')
    const ground = container.querySelector('.terrain-fill')
    expect(ground).toBeTruthy()
    // A closed shape, so it reads as solid earth rather than a second line.
    expect(ground!.getAttribute('d')).toMatch(/Z$/)
  })

  it('switches the reference without redrawing the same numbers', () => {
    const { container } = render(<Barograph {...props} />)
    const altPath = () => container.querySelector('.alt-line')!.getAttribute('d')

    const asTerrain = altPath()
    expect(screen.getByText('altitude (m)')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Above ground' }))
    expect(screen.getByText('above ground (m)')).toBeTruthy()
    expect(altPath()).not.toBe(asTerrain)

    // The axis has to be rescaled to clearances, not altitudes. Plotting
    // the wrong array would still draw a plausible-looking line, so check
    // the numbers: these are heights above ground, a few hundred metres,
    // not heights above the sea, which here are over a kilometre.
    const ticks = [...container.querySelectorAll('.tick-y')].map((n) =>
      Number(n.textContent),
    )
    expect(ticks.length).toBeGreaterThan(1)
    expect(Math.max(...ticks)).toBeLessThan(900)
    expect(Math.min(...ticks)).toBeLessThan(200)
    // Above ground, the reference line is the ground itself.
    expect(screen.getByText('ground')).toBeTruthy()
    // And the silhouette is gone: in that view the ground *is* the axis.
    expect(container.querySelector('.terrain-fill')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Above launch' }))
    expect(screen.getByText('above launch (m)')).toBeTruthy()
    expect(screen.getByText(/^launch \d+ m$/)).toBeTruthy()
  })

  it('reports the calibration residual rather than hiding it', () => {
    expect(SERIES.terrain_closure_m).not.toBeNull()
    render(<Barograph {...props} />)
    expect(screen.getByText(/terrain closes [+-]?\d+ m at landing/)).toBeTruthy()
  })

  it('falls back to above-launch when a flight has no elevation data', () => {
    const noTerrain: FlightSeries = {
      ...SERIES,
      terrain_source: 'none',
      alt_msl_m: null,
      ground_elev_m: SERIES.ground_elev_m.map(() => null),
      agl_m: SERIES.agl_m.map(() => null),
      terrain_closure_m: null,
    }
    const { container } = render(<Barograph {...props} series={noTerrain} />)

    expect(
      screen.getByRole('button', { name: 'Above launch' }).getAttribute('aria-pressed'),
    ).toBe('true')
    expect(container.querySelector('.terrain-fill')).toBeNull()
    expect(container.querySelector('.alt-line')).toBeTruthy()
    for (const name of ['Terrain', 'Above ground']) {
      expect(
        (screen.getByRole('button', { name }) as HTMLButtonElement).disabled,
      ).toBe(true)
    }
  })

  it('does not crash on a response that predates terrain', () => {
    // A cached old payload has none of the terrain fields at all, so the
    // guard has to check the arrays exist and not just the flag.
    const legacy = { ...SERIES } as Record<string, unknown>
    for (const key of [
      'terrain_source', 'alt_msl_m', 'ground_elev_m', 'agl_m',
      'terrain_closure_m', 'altitude_source',
    ]) {
      delete legacy[key]
    }
    const { container } = render(
      <Barograph {...props} series={legacy as unknown as FlightSeries} />,
    )
    expect(container.querySelector('.alt-line')).toBeTruthy()
    expect(container.querySelector('.terrain-fill')).toBeNull()
  })

  it('leaves a gap in the silhouette where elevation data is missing', () => {
    const holed: FlightSeries = {
      ...SERIES,
      ground_elev_m: SERIES.ground_elev_m.map((v, i) =>
        i > 100 && i < 140 ? null : v,
      ),
    }
    const { container } = render(<Barograph {...props} series={holed} />)
    const d = container.querySelector('.terrain-fill')!.getAttribute('d') ?? ''
    // A second move command: the fill restarts after the gap rather than
    // interpolating across ground nobody measured.
    expect((d.match(/M/g) ?? []).length).toBeGreaterThan(1)
  })

  it('puts height above ground in the hover tooltip', () => {
    const { container } = render(<Barograph {...props} />)
    const svg = container.querySelector('svg')!
    svg.getBoundingClientRect = () =>
      ({ left: 0, top: 0, width: 900, height: 300 }) as DOMRect
    fireEvent.pointerMove(svg, { clientX: 400, clientY: 150 })

    // Scoped to the tooltip: "Above ground" is also a mode button, and an
    // unscoped query would pass on the button alone.
    const tooltip = within(container.querySelector('.chart-tooltip') as HTMLElement)
    // Read each value from beside its own label, so the assertion cannot
    // be satisfied by some other row that happens to look like a height.
    for (const label of ['Above ground', 'Ground']) {
      const row = tooltip.getByText(label).closest('div') as HTMLElement
      expect(row.querySelector('dd')!.textContent).toMatch(/^-?\d+ m$/)
    }
  })
})

// --- track map ---------------------------------------------------------

describe('track map', () => {
  /** jsdom reports every element as zero-sized, which Leaflet treats as a
   *  broken map. Giving the container a size lets the real build run. */
  function sizedContainer() {
    const node = document.createElement('div')
    Object.defineProperty(node, 'clientWidth', { value: 800 })
    Object.defineProperty(node, 'clientHeight', { value: 420 })
    document.body.appendChild(node)
    return node
  }

  it('builds without throwing', () => {
    // The regression that motivated this test: the view has to be fitted
    // before any vector layer is added. Adding a polyline to a map with no
    // centre or zoom throws from inside Leaflet's renderer, which the
    // component caught and showed as "map could not be drawn" — so the map
    // silently never worked.
    const { map, teardown } = buildMap(
      sizedContainer(),
      SERIES,
      DETAIL.analysis.opportunities.worked,
      DETAIL.analysis.opportunities.missed,
    )
    expect(map.getZoom()).toBeGreaterThan(0)
    expect(map.getCenter()).toBeTruthy()
    teardown()
  })

  it('fits the view to the whole track', () => {
    const { map, teardown } = buildMap(sizedContainer(), SERIES, [], [])
    const bounds = map.getBounds()
    for (let i = 0; i < SERIES.lat.length; i += 50) {
      expect(bounds.contains([SERIES.lat[i], SERIES.lon[i]])).toBe(true)
    }
    teardown()
  })

  it('offers a topographic layer with contours by default', () => {
    localStorage.removeItem('fd-map-layer')
    const node = sizedContainer()
    const { map, teardown } = buildMap(node, SERIES, [], [])
    let topo = false
    map.eachLayer((layer) => {
      const url = (layer as { _url?: string })._url ?? ''
      if (url.includes('opentopomap')) topo = true
    })
    expect(topo).toBe(true)
    teardown()
  })

  it('adds a fullscreen control', () => {
    const node = sizedContainer()
    const { teardown } = buildMap(node, SERIES, [], [])
    expect(node.querySelector('.fd-fullscreen')).toBeTruthy()
    teardown()
  })

  it('builds for a flight with no lift encounters', () => {
    const { teardown } = buildMap(sizedContainer(), SERIES_SLEDDER, [], [])
    teardown()
  })
})

// --- wind --------------------------------------------------------------

describe('wind', () => {
  it('names the per-circle fit as the source and shows its error bar', async () => {
    expect(DETAIL.analysis.wind.source).toBe('circle-fit')
    render(<FlightDetail flightId={DETAIL.id} onBack={() => {}} />)
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'Wind' })).toBeTruthy(),
    )
    expect(screen.getByText(/fitted to \d+ circles/i)).toBeTruthy()
    expect(screen.getByText('Confidence')).toBeTruthy()
    // The error bar is the point of the fit, so it has to reach the screen
    // and not just the JSON. A figure without it reads as exact.
    expect(screen.getByText('Give or take')).toBeTruthy()
    expect(screen.getByText(/± \d+\.\d/)).toBeTruthy()
  })

  it('shows both independent cross-checks against the headline', async () => {
    // Two methods that share no algebra landing on the same wind is the
    // only evidence available that either is right, so the comparison is
    // on the page rather than buried in a docstring.
    render(<FlightDetail flightId={DETAIL.id} onBack={() => {}} />)
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'Wind' })).toBeTruthy(),
    )
    expect(screen.getByText('Circle-centre check')).toBeTruthy()
    expect(screen.getByText('Whole-flight check')).toBeTruthy()
  })

  it('measures wind from one turn run that has no second circle', async () => {
    // The 9 Nov flight: three circles, none of them in a run with a
    // second, so differencing circle centres gets nothing and only the fit
    // can speak. This flight reported no measurable wind before the fit.
    expect(SLEDDER.analysis.wind.source).toBe('circle-fit')
    expect(SLEDDER.analysis.wind.n_circles).toBe(0)
    expect(SLEDDER.analysis.wind.n_fit_circles).toBeGreaterThan(0)

    render(<FlightDetail flightId={SLEDDER.id} onBack={() => {}} />)
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'Wind' })).toBeTruthy(),
    )
    expect(screen.getByText(/fitted to \d+ circles/i)).toBeTruthy()
    // No second circle in any run, so the centroid cross-check has nothing
    // to say and its row must be absent rather than showing a blank.
    expect(screen.queryByText('Circle-centre check')).toBeNull()
  })

  it('says so plainly when no circle was complete enough to fit', async () => {
    // No flight in the captured set lacks a complete circle any more --
    // which is the whole result -- so the fallback branch is driven with a
    // constructed response. The Python suite covers the two real flights
    // that still land here.
    const noCircles = {
      ...SLEDDER,
      analysis: {
        ...SLEDDER.analysis,
        wind: {
          ...SLEDDER.analysis.wind,
          source: 'whole-flight fit' as const,
          confidence: 'low' as const,
          n_fit_circles: 0,
          n_circles: 0,
          speed_stderr_kmh: null,
          from_stderr_deg: null,
          fit_reduced_chi_square: null,
          drift_agreement_deg: null,
          circle_fits: [],
        },
      },
    }
    mockApi({ '/api/flights/8': noCircles })

    render(<FlightDetail flightId={SLEDDER.id} onBack={() => {}} />)
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'Wind' })).toBeTruthy(),
    )
    expect(screen.getByText(/assumes a constant airspeed/i)).toBeTruthy()
    // No fitted circles means no fitted error bar to show.
    expect(screen.queryByText('Give or take')).toBeNull()
  })

  it('does not report a fitted airspeed', async () => {
    // It was the wing's trim speed dressed up as a measurement.
    render(<FlightDetail flightId={DETAIL.id} onBack={() => {}} />)
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'Wind' })).toBeTruthy(),
    )
    expect(screen.queryByText(/fitted airspeed/i)).toBeNull()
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

// --- evidence-linked flags ---------------------------------------------
//
// The claim is cheap; the link is the feature. So the tests that matter
// here are the ones that check a chip really moves the chart to the second
// the flag cited, and that a flight with nothing to say says nothing.
//
// The sledder is the flight with flags (it left the launch area inside
// three minutes and started three of its ten turns in sink); the thermic
// flight has none, which exercises the silent path on real data rather
// than on a hand-built empty object.

/** 'HH:MM:SS' -> seconds since midnight. */
function utcSeconds(time: string): number {
  const [h, m, s] = time.split(':').map(Number)
  return h * 3600 + m * 60 + s
}

/** 'M:SS' (what the barograph tooltip renders) -> seconds. */
function elapsedSeconds(label: string): number {
  const [m, s] = label.split(':').map(Number)
  return m * 60 + s
}

describe('evidence-linked flags', () => {
  const FLAGS = SLEDDER.analysis.flags ?? []

  it('the fixture really carries flags with evidence', () => {
    // Guards every test below: if a threshold change empties the sledder's
    // flags, those tests would all pass while checking nothing.
    expect(FLAGS.length).toBeGreaterThan(0)
    for (const flag of FLAGS) expect(flag.evidence.length).toBeGreaterThan(0)
  })

  it('states each observation and what it does and does not mean', () => {
    render(<FlightFlags flags={FLAGS} />)
    expect(screen.getByText('What stood out')).toBeTruthy()
    for (const flag of FLAGS) {
      expect(screen.getByText(flag.headline)).toBeTruthy()
      // The caveat is shown, not hidden behind a tooltip: a rule-based
      // claim without its limits is the thing this feature exists to avoid.
      expect(screen.getByText(flag.detail)).toBeTruthy()
    }
  })

  it('offers one control per cited span, each labelled with its own time', () => {
    const { container } = render(<FlightFlags flags={FLAGS} />)
    const chips = container.querySelectorAll('.flag-chip')
    const expected = FLAGS.reduce((n, flag) => n + flag.evidence.length, 0)
    expect(chips).toHaveLength(expected)

    // Identity by text, never position or colour: every chip names the
    // second it points at and what was happening there.
    for (const flag of FLAGS) {
      for (const span of flag.evidence) {
        const chip = [...chips].find((node) =>
          node.textContent?.includes(span.start_utc),
        )
        expect(chip).toBeTruthy()
        expect(chip!.textContent).toContain(span.label)
      }
    }
  })

  it('says nothing at all when a flight has no flags', () => {
    // Real data, not a stub: the thermic flight genuinely fires no rule.
    expect(DETAIL.analysis.flags).toHaveLength(0)
    const { container } = render(<FlightFlags flags={DETAIL.analysis.flags} />)
    expect(container.querySelector('.flag-list')).toBeNull()
    expect(screen.queryByText('What stood out')).toBeNull()
  })

  it('does not crash on a response that predates flags', () => {
    // An older payload has no flags key at all, so the guard has to
    // tolerate undefined rather than assuming an array.
    const { container } = render(<FlightFlags flags={undefined} />)
    expect(container.querySelector('.flag-list')).toBeNull()
  })

  it('reports the evidence count once there is more than one span', () => {
    const many = FLAGS.find((flag) => flag.evidence.length > 1)
    expect(many).toBeTruthy()
    render(<FlightFlags flags={[many!]} />)
    expect(screen.getByText(`Evidence (${many!.evidence.length})`)).toBeTruthy()
  })

  it('moves the barograph to the exact second a chip cites', async () => {
    // The whole point of the feature, end to end through FlightDetail:
    // hovering a chip has to drive the same cursor the barograph reads.
    render(<FlightDetail flightId={SLEDDER.id} onBack={() => {}} />)
    await waitFor(() => expect(screen.getByText('What stood out')).toBeTruthy())
    await waitFor(() => expect(document.querySelector('.alt-line')).toBeTruthy())

    const span = FLAGS[0].evidence[0]
    const chip = [...document.querySelectorAll('.flag-chip')].find((node) =>
      node.textContent?.includes(span.start_utc),
    ) as HTMLElement
    expect(chip).toBeTruthy()

    expect(document.querySelector('.crosshair')).toBeNull()
    fireEvent.pointerEnter(chip)
    await waitFor(() => expect(document.querySelector('.crosshair')).toBeTruthy())

    // Where it landed, checked against the clock rather than against the
    // index plumbing that put it there. The chip's UTC start minus the
    // flight's launch time is the elapsed second it should point at; the
    // chart can only resolve to a decimated sample, so allow one step.
    const tooltip = document.querySelector('.chart-tooltip') as HTMLElement
    const timeRow = within(tooltip).getByText('Time').closest('div') as HTMLElement
    const shown = elapsedSeconds(timeRow.querySelector('dd')!.textContent ?? '')
    const wanted =
      utcSeconds(span.start_utc) -
      utcSeconds(SLEDDER.analysis.metrics.launch_time_utc)
    expect(Math.abs(shown - wanted)).toBeLessThanOrEqual(SERIES_SLEDDER.decimation)
  })

  it('clears the highlight when the pointer leaves the panel', async () => {
    render(<FlightDetail flightId={SLEDDER.id} onBack={() => {}} />)
    await waitFor(() => expect(screen.getByText('What stood out')).toBeTruthy())

    const list = document.querySelector('.flag-list') as HTMLElement
    fireEvent.pointerEnter(document.querySelector('.flag-chip') as HTMLElement)
    await waitFor(() => expect(document.querySelector('.crosshair')).toBeTruthy())

    fireEvent.pointerLeave(list)
    await waitFor(() => expect(document.querySelector('.crosshair')).toBeNull())
  })

  it('counts flags in the logbook, and dashes a flight never measured', async () => {
    const withFlags = FLIGHTS.find((f) => (f.n_flags ?? 0) > 0)
    expect(withFlags).toBeTruthy()

    // A row imported before flags existed reads NULL, which must not
    // render as a confident zero.
    mockApi({
      '/api/flights': [
        { ...FLIGHTS[0], id: 9001, n_flags: null },
        { ...withFlags!, id: 9002 },
      ],
    })
    render(<FlightList onOpen={() => {}} />)
    await waitFor(() => expect(screen.getByRole('table')).toBeTruthy())

    const table = screen.getByRole('table')
    expect(within(table).getByRole('button', { name: /flags/i })).toBeTruthy()
    const bodyRows = [...table.querySelectorAll('tbody tr')]
    const flagCell = (row: Element) =>
      [...row.querySelectorAll('td')].at(-1)!.textContent

    expect(bodyRows.some((row) => flagCell(row) === '–')).toBe(true)
    expect(
      bodyRows.some((row) => flagCell(row) === String(withFlags!.n_flags)),
    ).toBe(true)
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

  it('offers range and grouping controls', async () => {
    render(<Trends />)
    await waitFor(() => expect(screen.getByText('Across flights')).toBeTruthy())
    expect(screen.getByRole('group', { name: /range/i })).toBeTruthy()
    expect(screen.getByRole('group', { name: /group by/i })).toBeTruthy()
    for (const label of ['All time', '30 days', '90 days', 'Custom']) {
      expect(screen.getByRole('button', { name: label })).toBeTruthy()
    }
    for (const label of ['Per flight', 'Weekly', 'Monthly']) {
      expect(screen.getByRole('button', { name: label })).toBeTruthy()
    }
  })

  it('shows date inputs only for a custom range', async () => {
    render(<Trends />)
    await waitFor(() => expect(screen.getByText('Across flights')).toBeTruthy())
    expect(screen.queryByLabelText('From date')).toBeNull()
    screen.getByRole('button', { name: 'Custom' }).click()
    await waitFor(() => expect(screen.getByLabelText('From date')).toBeTruthy())
    expect(screen.getByLabelText('To date')).toBeTruthy()
  })

  it('groups into fewer, averaged buckets', async () => {
    const { container } = render(<Trends />)
    await waitFor(() => expect(screen.getByText('Across flights')).toBeTruthy())
    const perFlightBars = container.querySelectorAll('.trend-chart rect').length

    screen.getByRole('button', { name: 'Monthly' }).click()
    await waitFor(() =>
      expect(screen.getByText(/averages the flights in that month/i)).toBeTruthy(),
    )
    const monthlyBars = container.querySelectorAll('.trend-chart rect').length
    expect(monthlyBars).toBeLessThan(perFlightBars)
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

  it('says so when a range excludes every flight', async () => {
    render(<Trends />)
    await waitFor(() => expect(screen.getByText('Across flights')).toBeTruthy())
    screen.getByRole('button', { name: 'Custom' }).click()
    const from = (await screen.findByLabelText('From date')) as HTMLInputElement
    // A window after every stored flight.
    fireEvent.change(from, { target: { value: '2099-01-01' } })
    await waitFor(() =>
      expect(screen.getByText(/no flights fall in this range/i)).toBeTruthy(),
    )
  })

  it('reads a point under the cursor instead of being stuck on the latest', async () => {
    // The chart was inert: every facet showed the most recent flight and
    // hovering did nothing, which made the rest of the bars unreadable.
    const { container } = render(<Trends />)
    await waitFor(() => expect(screen.getByText('Across flights')).toBeTruthy())

    const chart = container.querySelector('.trend-chart') as SVGSVGElement
    expect(chart).toBeTruthy()
    // jsdom has no layout, so the chart reports zero width and the hover
    // maths cannot run; give it a box to measure against.
    chart.getBoundingClientRect = () =>
      ({ left: 0, top: 0, width: 240, height: 46, right: 240, bottom: 46, x: 0, y: 0, toJSON: () => {} }) as DOMRect

    const before = container.querySelector('.trend-note')?.textContent ?? ''
    fireEvent.pointerMove(chart, { clientX: 12, clientY: 20 })
    await waitFor(() => {
      const after = container.querySelector('.trend-note')?.textContent ?? ''
      expect(after).not.toBe(before)
    })
    // Hovering one facet highlights the same point in all of them.
    expect(container.querySelectorAll('.trend-hover-band').length).toBeGreaterThan(1)
  })
})

// --- lift map ----------------------------------------------------------

// --- polar -------------------------------------------------------------

describe('polar', () => {
  it('shows the measured point with its weight and uncertainty', async () => {
    const { container } = render(<Polar />)
    await waitFor(() => expect(screen.getByText('Measured sink')).toBeTruthy())
    // Scoped to the headline tiles: 'Sink' and 'Airspeed' are also column
    // headers further down, and the assertion is about the headline.
    const stats = within(container.querySelector('.stat-grid') as HTMLElement)
    expect(stats.getByText('Sink')).toBeTruthy()
    expect(stats.getByText('Airspeed')).toBeTruthy()
    expect(stats.getByText('Glide ratio')).toBeTruthy()
    // A sink rate read at the wrong load is simply wrong, so the declared
    // weight has to be on screen next to the number.
    expect(stats.getByText('At all-up weight')).toBeTruthy()
    expect(stats.getByText(`${POLAR.at_weight_kg.toFixed(0)} kg`)).toBeTruthy()
  })

  it('says the weight came from the pilot, not from the log', async () => {
    expect(POLAR.wing_loading_kg_m2).toBeNull()
    render(<Polar />)
    await waitFor(() => expect(screen.getByText('Measured sink')).toBeTruthy())
    expect(screen.getByText(/no IGC field carries it/i)).toBeTruthy()
  })

  it('states that one glide is one point rather than a curve', async () => {
    render(<Polar />)
    await waitFor(() => expect(screen.getByText('Measured sink')).toBeTruthy())
    expect(screen.getByText(/one point on the polar, not a curve/i)).toBeTruthy()
    // And nothing joins the marks on the chart.
    expect(screen.getByText(/Nothing joins the marks/i)).toBeTruthy()
  })

  it('draws the points without a connecting path', async () => {
    const { container } = render(<Polar />)
    await waitFor(() => expect(screen.getByText('Measured sink')).toBeTruthy())
    const chart = container.querySelector('svg.chart')
    expect(chart).toBeTruthy()
    // A <path> would be a fitted curve. There must not be one: the only
    // marks are dots, error bars and the axis/grid lines.
    expect(chart!.querySelectorAll('path')).toHaveLength(0)
    expect(chart!.querySelectorAll('circle.polar-dot').length).toBeGreaterThan(0)
  })

  it('carries a labelled legend for both kinds of measurement', async () => {
    // Identity is never colour alone, and a sink with no airspeed is a
    // different kind of thing from a full point.
    render(<Polar />)
    await waitFor(() => expect(screen.getByText('Measured sink')).toBeTruthy())
    expect(screen.getByText('measured sink and airspeed')).toBeTruthy()
    expect(screen.getByText('sink measured, airspeed unknown')).toBeTruthy()
  })

  it('reports the airmass error it measured across calm flights', async () => {
    expect(POLAR.n_calm).toBeGreaterThan(1)
    render(<Polar />)
    await waitFor(() =>
      expect(screen.getByText('The flights that qualified')).toBeTruthy(),
    )
    expect(screen.getByText(/largest uncertainty here/i)).toBeTruthy()
  })

  it('shows the rejected flights, which are the evidence it works', async () => {
    const rejected = POLAR.flights.filter((f) => !f.is_calm)
    expect(rejected.length).toBeGreaterThan(0)
    render(<Polar />)
    await waitFor(() =>
      expect(
        screen.getByText(`The ${rejected.length} flights that did not`),
      ).toBeTruthy(),
    )
    expect(screen.getByText(/would be useless/i)).toBeTruthy()
  })

  it('re-weights the point on the square-root law', async () => {
    render(<Polar />)
    await waitFor(() => expect(screen.getByText('Measured sink')).toBeTruthy())
    const heavier = POLAR.at_weight_kg + 15
    fireEvent.click(screen.getByRole('button', { name: `${heavier} kg` }))
    const sink = POLAR.best_point!.sink_ms
    const expected = sink * Math.sqrt(heavier / POLAR.at_weight_kg)
    await waitFor(() =>
      expect(screen.getByText(`${expected.toFixed(2)} m/s`)).toBeTruthy(),
    )
    // Heavier always sinks faster. A sign slip here would invert every
    // re-weighted figure while still looking like a number.
    expect(expected).toBeLessThan(sink)
  })

  it('explains what flight would produce a point when none has', async () => {
    // The degradation that matters: no qualifying data must read as an
    // explanation, never as an empty chart.
    mockApi({
      '/api/polar': {
        ...POLAR,
        n_calm: 0,
        points: [],
        best_point: null,
        best_point_file: null,
        sink_range_ms: null,
        airmass_systematic_ms: null,
        flights: POLAR.flights.map((f) => ({
          ...f,
          is_calm: false,
          point: null,
          reasons: f.reasons.length ? f.reasons : ['there was real lift in the air'],
        })),
      },
    })
    render(<Polar />)
    await waitFor(() => expect(screen.getByText('No polar yet')).toBeTruthy())
    expect(
      screen.getByText(/A polar point needs a deliberate smooth-air glide/i),
    ).toBeTruthy()
    expect(screen.queryByText('Measured sink')).toBeNull()
    expect(document.querySelector('svg.chart')).toBeNull()
  })

  it('says so when there are no flights at all', async () => {
    mockApi({ '/api/polar': { ...POLAR, n_flights: 0, flights: [], points: [] } })
    render(<Polar />)
    await waitFor(() => expect(screen.getByText('Nothing to measure yet')).toBeTruthy())
  })

  it('surfaces the caveats rather than burying them', async () => {
    expect(POLAR.warnings.length).toBeGreaterThan(0)
    render(<Polar />)
    await waitFor(() => expect(screen.getByText(/read these first/i)).toBeTruthy())
  })
})

describe('lift map', () => {
  it('summarises what went into the map', async () => {
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Where you find lift')).toBeTruthy())
    expect(screen.getByText('Flights pooled')).toBeTruthy()
    expect(screen.getByText('Squares shown')).toBeTruthy()
    expect(screen.getByText('Typical air here')).toBeTruthy()
  })

  it('offers resolution and confidence controls', async () => {
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Where you find lift')).toBeTruthy())
    expect(screen.getByRole('group', { name: /square size/i })).toBeTruthy()
    expect(screen.getByRole('group', { name: /seen on at least/i })).toBeTruthy()
    expect(screen.getByRole('button', { name: '200 m' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '8 flights' })).toBeTruthy()
  })

  it('states the two limits of the map rather than burying them', async () => {
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Where you find lift')).toBeTruthy())
    // Sampling bias and thermal drift both change how the map should be read.
    expect(screen.getByText(/maps where you flew, not where lift is/i)).toBeTruthy()
    expect(screen.getByText(/downwind of whatever set them off/i)).toBeTruthy()
  })

  it('separates proven lift from the merely strongest square', async () => {
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Most consistent lift')).toBeTruthy())
    expect(
      screen.getByText(/may just be one or two good days/i),
    ).toBeTruthy()
  })

  it('also shows where the air reliably sinks', async () => {
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Where the air sinks')).toBeTruthy())
  })

  it('surfaces the analysis caveats', async () => {
    expect(HEATMAP.warnings.length).toBeGreaterThan(0)
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText(/read these first/i)).toBeTruthy())
  })

  it('says so when there is nothing to map', async () => {
    mockApi({})
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            ...HEATMAP,
            cells: [],
            n_flights: 0,
            site_n_flights: 0,
            climb_starts: [],
          }),
          { status: 200 },
        ),
      ),
    )
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Nothing to map yet')).toBeTruthy())
  })

  it('offers a height band for every slice the backend reports', async () => {
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Where you find lift')).toBeTruthy())
    expect(screen.getByRole('group', { name: /height above ground/i })).toBeTruthy()
    // Labelled from the thresholds in the payload, never from numbers
    // repeated in the component.
    expect(screen.getByRole('button', { name: 'All heights' })).toBeTruthy()
    expect(
      screen.getByRole('button', { name: `under ${HEATMAP.low_band_top_m} m` }),
    ).toBeTruthy()
    expect(
      screen.getByRole('button', {
        name: `${HEATMAP.low_band_top_m}–${HEATMAP.mid_band_top_m} m`,
      }),
    ).toBeTruthy()
    expect(
      screen.getByRole('button', { name: `over ${HEATMAP.mid_band_top_m} m` }),
    ).toBeTruthy()
  })

  it('hides the no-terrain-data band when there is nothing in it', async () => {
    expect(HEATMAP.n_samples_no_agl).toBe(0)
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Where you find lift')).toBeTruthy())
    expect(screen.queryByRole('button', { name: /no terrain data/i })).toBeNull()
  })

  it('offers the no-terrain-data band when some fixes lack elevation', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(JSON.stringify({ ...HEATMAP, n_samples_no_agl: 400 }), {
          status: 200,
        }),
      ),
    )
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Where you find lift')).toBeTruthy())
    expect(screen.getByRole('button', { name: /no terrain data/i })).toBeTruthy()
  })

  it('asks for the band the pilot picked', async () => {
    const asked: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        asked.push(String(input))
        return new Response(JSON.stringify(HEATMAP), { status: 200 })
      }),
    )
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Where you find lift')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /^under /i }))
    await waitFor(() =>
      expect(asked.some((url) => url.includes('band=low'))).toBe(true),
    )
  })

  it('distinguishes an empty band from an empty logbook', async () => {
    // A band with no squares is "you have never flown here at that
    // height", which is not "import some flights".
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            ...HEATMAP,
            band: 'high',
            cells: [],
            n_flights: 0,
            site_n_flights: 28,
          }),
          { status: 200 },
        ),
      ),
    )
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Nothing at this height')).toBeTruthy())
    expect(screen.queryByText('Nothing to map yet')).toBeNull()
  })

  it('names the height the squares describe, not only the altitude', async () => {
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Most consistent lift')).toBeTruthy())
    expect(screen.getAllByText('Above ground').length).toBeGreaterThan(0)
  })

  it('says what the clearance floor took out', async () => {
    render(<LiftMap />)
    await waitFor(() => expect(screen.getByText('Where you find lift')).toBeTruthy())
    expect(
      screen.getByText(new RegExp(`within ${HEATMAP.min_agl_m} m of the ground`)),
    ).toBeTruthy()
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
    window.location.hash = `#/flights/${DETAIL.id}`
    render(<App />)
    await waitFor(() => expect(screen.getByText('The flight')).toBeTruthy())
  })

  it('routes to the lift map via the hash', async () => {
    window.location.hash = '#/lift'
    render(<App />)
    await waitFor(() => expect(screen.getByText('Where you find lift')).toBeTruthy())
  })

  it('routes to the polar via the hash', async () => {
    window.location.hash = '#/polar'
    render(<App />)
    await waitFor(() => expect(screen.getByText('Measured sink')).toBeTruthy())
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

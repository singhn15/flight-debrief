/** Where this pilot has found lift, pooled across every flight.
 *
 * The grid is coloured against the *site median*, not against zero. A
 * pilot spends disproportionate time circling in rising air, so the pooled
 * median is positive and a zero midpoint would paint almost everything as
 * lift. Centred on the median, a square answers the question that matters:
 * is this air better or worse than typical here?
 *
 * Opacity carries confidence — how many separate flights visited the
 * square. One flight's thermal is one day's weather, however long it
 * lasted, so a thinly-visited square is drawn faint and the threshold is
 * adjustable.
 *
 * And a square is not one place. Height above the ground splits it: the air
 * 60 m over a spur is a trigger you have to commit to the slope for, the
 * same coordinates 400 m up is a thermal that has already drifted off
 * whatever made it. Mixing them averages opposite advice, so the height
 * band is a filter beside square size and confidence.
 */
import { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { api, errorMessage, type HeatCell, type Heatmap, type HeightBand } from '../api'
import { Card, DataTable, Empty, ErrorNote, Spinner, Stat, StatGrid, Warnings } from '../components/ui'
import { metres, num, vario } from '../format'
import { BASE_LAYERS, DEFAULT_LAYER, LAYER_STORAGE_KEY, addFullscreenControl, isDark } from '../components/mapkit'
import '../components/charts.css'

const CELL_SIZES = [100, 150, 200, 300]
const FLIGHT_BARS = [2, 3, 5, 8]

/** The band buttons, labelled from the thresholds the backend reports
 *  rather than from numbers repeated here — the two would drift apart the
 *  first time the config changed.
 *
 *  'unknown' is deliberately absent unless there is something in it: on a
 *  warm tile cache it is always empty, and an always-empty control teaches
 *  the reader to ignore the row. */
function bandChoices(data: Heatmap): { band: HeightBand; label: string }[] {
  const low = data.low_band_top_m
  const mid = data.mid_band_top_m
  const choices: { band: HeightBand; label: string }[] = [
    { band: 'all', label: 'All heights' },
    { band: 'low', label: `under ${low} m` },
    { band: 'mid', label: `${low}–${mid} m` },
    { band: 'high', label: `over ${mid} m` },
  ]
  if (data.n_samples_no_agl > 0) {
    choices.push({ band: 'unknown', label: 'no terrain data' })
  }
  return choices
}

/** What each band means for a pilot, which the heights alone do not say. */
const BAND_MEANING: Record<HeightBand, string> = {
  all: 'Every height mixed together, which is the map before terrain came into it.',
  low: 'On the terrain — ridge lift and triggers, with nowhere to go but the slope. These squares really do point at the ground feature under them.',
  mid: 'Clear of the slope but still over the spur that made the thermal. The normal working band.',
  high: 'Free of the terrain. The thermal has drifted from its trigger, so the square says where you crossed it, not where it came from.',
  unknown:
    'Fixes with no elevation data under them, so their height above the ground is not known. Re-import those flights to fetch the missing terrain tiles.',
}

/** Diverging scale around the site median. Capped at ±1 m/s of difference:
 *  beyond that the colour stops changing, so one extreme square doesn't
 *  flatten the rest of the map into the midpoint. */
const SPREAD_MS = 1.0

function cellColor(relative: number, dark: boolean): string {
  const climb = dark ? [57, 135, 229] : [42, 120, 214]
  const sink = dark ? [230, 103, 103] : [227, 73, 72]
  const neutral = dark ? [120, 120, 115] : [176, 175, 168]
  const t = Math.max(-1, Math.min(1, relative / SPREAD_MS))
  const pole = t >= 0 ? climb : sink
  const mix = Math.abs(t)
  const ch = (i: number) => Math.round(neutral[i] + (pole[i] - neutral[i]) * mix)
  return `rgb(${ch(0)},${ch(1)},${ch(2)})`
}

/** Faint where few flights have been, solid where many have. The floor
 *  has to stay high enough to read against terrain tiles; the base layer
 *  is dimmed to meet it halfway. */
function cellOpacity(nFlights: number, minFlights: number): number {
  const over = nFlights - minFlights
  return Math.min(0.92, 0.5 + over * 0.07)
}

/** The topographic base is detailed enough to compete with the data drawn
 *  on top of it. Dimming it keeps the terrain readable as context while
 *  letting the grid dominate. */
const BASE_DIM = 0.45

export function LiftMap() {
  const [data, setData] = useState<Heatmap | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [cellM, setCellM] = useState(150)
  const [minFlights, setMinFlights] = useState(3)
  const [band, setBand] = useState<HeightBand>('all')
  const [showStarts, setShowStarts] = useState(false)

  useEffect(() => {
    let active = true
    setLoading(true)
    void (async () => {
      try {
        const result = await api.heatmap(cellM, minFlights, band)
        if (active) {
          setData(result)
          setError(null)
        }
      } catch (err) {
        if (active) setError(errorMessage(err))
      } finally {
        if (active) setLoading(false)
      }
    })()
    return () => {
      active = false
    }
  }, [cellM, minFlights, band])

  if (error && !data) {
    return <ErrorNote title="Could not build the lift map" detail={error} />
  }
  if (!data && loading) {
    return <Spinner label="Pooling every flight — this takes a few seconds" />
  }
  if (!data) return <ErrorNote title="Could not build the lift map" />
  // site_n_flights, not n_flights: with a height band selected n_flights
  // counts only the flights that reached that band, and an empty band is
  // "you have never flown here at that height", not "import some flights".
  if (data.site_n_flights === 0) {
    return (
      <Empty
        title="Nothing to map yet"
        detail="Import some flights and this will show where you have found lift."
      />
    )
  }

  const proven = data.cells.filter((c) => c.n_flights >= Math.max(minFlights + 2, 5))

  return (
    <>
      <Warnings items={data.warnings} />

      <Card
        title="Where you find lift"
        subtitle={`Every airborne second of ${data.site_n_flights} flights pooled onto a grid, split by height above the ground. Each flight's vario is measured against its own neutral-glide sink, so the colours describe the air rather than the day.`}
      >
        <StatGrid>
          <Stat
            label={data.band === 'all' ? 'Flights pooled' : 'Flights in this band'}
            value={data.n_flights}
            hint={
              data.band === 'all'
                ? 'every flight in the logbook'
                : `of ${data.site_n_flights} in the logbook`
            }
          />
          <Stat
            label="Airborne"
            value={`${data.total_hours.toFixed(1)} h`}
            hint={`${data.n_samples.toLocaleString()} fixes`}
          />
          <Stat
            label="Squares shown"
            value={data.cells.length}
            hint={`${data.n_cells_below_threshold} hidden as too thinly visited`}
          />
          <Stat
            label="Typical air here"
            value={vario(data.median_lift_ms)}
            hint={
              data.band === 'all'
                ? 'the line between better and worse'
                : `in this band · ${vario(data.site_median_lift_ms)} across all heights`
            }
          />
        </StatGrid>

        <Controls
          cellM={cellM}
          onCellM={setCellM}
          minFlights={minFlights}
          onMinFlights={setMinFlights}
          band={band}
          onBand={setBand}
          choices={bandChoices(data)}
          showStarts={showStarts}
          onShowStarts={setShowStarts}
          busy={loading}
        />

        {data.cells.length === 0 ? (
          <Empty
            title="Nothing at this height"
            detail={`No square has been visited on ${data.min_flights} separate flights with the ground that far below. Try a wider band or a lower confidence bar.`}
          />
        ) : (
          <>
            <HeatLayer data={data} showStarts={showStarts} />
            <Scale
              median={data.median_lift_ms}
              minFlights={minFlights}
              band={data.band}
            />
          </>
        )}

        <p className="muted-note" style={{ marginTop: 14 }}>
          <strong>{BAND_MEANING[data.band]}</strong>{' '}
          Everything within {data.min_agl_m} m of the ground is left out
          whatever the band —{' '}
          {(data.seconds_below_floor / 60).toFixed(0)} minutes of ground run,
          flare and rotor off the takeoff lip, which is not air you could
          have used.
        </p>

        <p className="muted-note" style={{ marginTop: 10 }}>
          This maps where you flew, not where lift is — a blank area is one
          you have never visited, and pilots tend to fly where they already
          expect lift. It also marks where thermals were <em>contacted</em>,
          which is downwind of whatever set them off: the lower the band, the
          closer that is to the trigger.
        </p>
      </Card>

      {proven.length > 0 && (
        <Card
          title="Most consistent lift"
          subtitle={`Squares worked on at least ${Math.max(minFlights + 2, 5)} separate flights. These are the ones worth planning around — the strongest square on the map may just be one or two good days.`}
        >
          <CellTable cells={proven.slice(0, 12)} median={data.median_lift_ms} />
        </Card>
      )}

      <Card
        title="Where the air sinks"
        subtitle="Squares that have reliably gone down. Worth knowing on a glide."
      >
        <CellTable
          cells={[...data.cells].sort((a, b) => a.mean_lift_ms - b.mean_lift_ms).slice(0, 8)}
          median={data.median_lift_ms}
        />
      </Card>
    </>
  )
}

function Controls({
  cellM,
  onCellM,
  minFlights,
  onMinFlights,
  band,
  onBand,
  choices,
  showStarts,
  onShowStarts,
  busy,
}: {
  cellM: number
  onCellM: (v: number) => void
  minFlights: number
  onMinFlights: (v: number) => void
  band: HeightBand
  onBand: (v: HeightBand) => void
  choices: { band: HeightBand; label: string }[]
  showStarts: boolean
  onShowStarts: (v: boolean) => void
  busy: boolean
}) {
  return (
    <div className="filters">
      <div className="filter">
        <span className="filter-label" id="agl-label">
          Height above ground
        </span>
        <div className="toggle-group" role="group" aria-labelledby="agl-label">
          {choices.map((choice) => (
            <button
              key={choice.band}
              aria-pressed={band === choice.band}
              onClick={() => onBand(choice.band)}
            >
              {choice.label}
            </button>
          ))}
        </div>
      </div>

      <div className="filter">
        <span className="filter-label" id="cell-label">
          Square size
        </span>
        <div className="toggle-group" role="group" aria-labelledby="cell-label">
          {CELL_SIZES.map((size) => (
            <button
              key={size}
              aria-pressed={cellM === size}
              onClick={() => onCellM(size)}
            >
              {size} m
            </button>
          ))}
        </div>
      </div>

      <div className="filter">
        <span className="filter-label" id="bar-label">
          Seen on at least
        </span>
        <div className="toggle-group" role="group" aria-labelledby="bar-label">
          {FLIGHT_BARS.map((bar) => (
            <button
              key={bar}
              aria-pressed={minFlights === bar}
              onClick={() => onMinFlights(bar)}
            >
              {bar} flights
            </button>
          ))}
        </div>
      </div>

      <div className="filter">
        <span className="filter-label">Overlay</span>
        <div className="toggle-group">
          <button
            aria-pressed={showStarts}
            onClick={() => onShowStarts(!showStarts)}
          >
            Climb starts
          </button>
        </div>
      </div>

      {busy && <span className="filter-busy">updating…</span>}
    </div>
  )
}

function HeatLayer({ data, showStarts }: { data: Heatmap; showStarts: boolean }) {
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<L.Map | null>(null)
  const cellLayer = useRef<L.LayerGroup | null>(null)
  const startLayer = useRef<L.LayerGroup | null>(null)
  const [failure, setFailure] = useState<string | null>(null)

  // Build the map once; the layers are redrawn as the data changes.
  useEffect(() => {
    const node = container.current
    if (!node || mapRef.current) return

    let map: L.Map
    let removeFullscreen: (() => void) | undefined
    try {
      map = L.map(node, { zoomControl: true, attributionControl: true })
      // The view must exist before any layer is added, or Leaflet's
      // renderer reads pixel bounds that have not been computed yet.
      map.setView([data.cells[0]?.lat ?? 0, data.cells[0]?.lon ?? 0], 13)

      const layers: Record<string, L.TileLayer> = {}
      for (const [name, spec] of Object.entries(BASE_LAYERS)) {
        layers[name] = L.tileLayer(spec.url, {
          maxZoom: spec.maxZoom,
          attribution: spec.attribution,
        })
      }
      for (const layer of Object.values(layers)) layer.setOpacity(BASE_DIM)
      const stored = localStorage.getItem(LAYER_STORAGE_KEY)
      layers[stored && layers[stored] ? stored : DEFAULT_LAYER].addTo(map)
      L.control.layers(layers, undefined, { position: 'topright' }).addTo(map)
      map.on('baselayerchange', (event: L.LayersControlEvent) => {
        localStorage.setItem(LAYER_STORAGE_KEY, event.name)
      })

      cellLayer.current = L.layerGroup().addTo(map)
      startLayer.current = L.layerGroup()
      removeFullscreen = addFullscreenControl(map, node)
      mapRef.current = map
    } catch (err) {
      console.error('lift map could not be drawn', err)
      setFailure(err instanceof Error ? err.message : String(err))
      return
    }

    return () => {
      removeFullscreen?.()
      map.remove()
      mapRef.current = null
      cellLayer.current = null
      startLayer.current = null
    }
  }, [data.cells])

  // Redraw the squares whenever the grid changes.
  useEffect(() => {
    const map = mapRef.current
    const layer = cellLayer.current
    if (!map || !layer) return

    layer.clearLayers()
    const dark = isDark()

    for (const cell of data.cells) {
      const relative = cell.mean_lift_ms - data.median_lift_ms
      L.rectangle(
        [
          [cell.lat_min, cell.lon_min],
          [cell.lat_max, cell.lon_max],
        ],
        {
          // A hairline in the fill colour closes the seams between
          // neighbouring squares, which otherwise show the base map
          // through a one-pixel grid.
          stroke: true,
          weight: 1,
          color: cellColor(relative, dark),
          opacity: cellOpacity(cell.n_flights, data.min_flights),
          fillColor: cellColor(relative, dark),
          fillOpacity: cellOpacity(cell.n_flights, data.min_flights),
        },
      )
        .addTo(layer)
        .bindTooltip(
          `${vario(cell.mean_lift_ms)} air · ${relative >= 0 ? '+' : ''}${relative.toFixed(2)} vs typical<br>` +
            `${cell.n_flights} flights · ${(cell.seconds / 60).toFixed(1)} min<br>` +
            `${metres(cell.mean_agl_m)} above the ground · ${metres(cell.mean_alt_m)} altitude`,
        )
    }

    if (data.bounds) {
      map.fitBounds(
        [
          [data.bounds.lat_min, data.bounds.lon_min],
          [data.bounds.lat_max, data.bounds.lon_max],
        ],
        { padding: [20, 20] },
      )
    }
  }, [data])

  // Climb starts: the lowest point of each worked climb, the closest thing
  // here to a trigger location.
  useEffect(() => {
    const map = mapRef.current
    const layer = startLayer.current
    if (!map || !layer) return

    layer.clearLayers()
    if (!showStarts) {
      map.removeLayer(layer)
      return
    }
    const dark = isDark()
    for (const start of data.climb_starts) {
      L.circleMarker([start.lat, start.lon], {
        radius: 3.5,
        stroke: false,
        fillColor: dark ? '#eda100' : '#c98500',
        fillOpacity: 0.85,
      })
        .addTo(layer)
        .bindTooltip(
          `Climb start · ${start.flight_date ?? ''} ${start.start_utc}<br>` +
            `${metres(start.alt_m)}, gained ${metres(start.gain_m)}`,
        )
    }
    layer.addTo(map)
  }, [data, showStarts])

  if (failure !== null) {
    return (
      <div className="map map-fallback">
        <div>
          <p>The map could not be drawn. The tables below are unaffected.</p>
          <code>{failure}</code>
        </div>
      </div>
    )
  }

  return (
    <div
      className="map lift-map"
      ref={container}
      role="img"
      aria-label={`Grid of ${data.cells.length} squares over the site, coloured by how the air compares with typical.`}
    />
  )
}

function Scale({
  median,
  minFlights,
  band,
}: {
  median: number
  minFlights: number
  band: HeightBand
}) {
  return (
    <div className="heat-legend">
      <div className="vario-scale">
        <span>{(median - SPREAD_MS).toFixed(1)} m/s</span>
        <div
          className="vario-scale-bar"
          style={{
            background:
              'linear-gradient(to right, var(--sink), var(--neutral), var(--climb))',
          }}
          aria-hidden="true"
        />
        <span>{(median + SPREAD_MS).toFixed(1)} m/s</span>
        <span className="scale-note">
          air relative to your glide · midpoint is the typical{' '}
          {vario(median)} {band === 'all' ? 'at this site' : 'in this band'}
        </span>
      </div>
      <p className="scale-note">
        Stronger colour means more flights have been through that square;
        anything seen on fewer than {minFlights} is hidden entirely.
      </p>
    </div>
  )
}

function CellTable({ cells, median }: { cells: HeatCell[]; median: number }) {
  return (
    <DataTable
      columns={[
        { key: 'where', label: 'Position' },
        { key: 'agl', label: 'Above ground', align: 'right' },
        { key: 'alt', label: 'Altitude', align: 'right' },
        { key: 'mean', label: 'Air', align: 'right' },
        { key: 'rel', label: 'vs typical', align: 'right' },
        { key: 'best', label: 'On a good day', align: 'right' },
        { key: 'flights', label: 'Flights', align: 'right' },
        { key: 'mins', label: 'Minutes', align: 'right' },
      ]}
      rows={cells.map((cell) => ({
        where: `${cell.lat.toFixed(4)}, ${cell.lon.toFixed(4)}`,
        agl: metres(cell.mean_agl_m),
        alt: metres(cell.mean_alt_m),
        mean: vario(cell.mean_lift_ms),
        rel: vario(cell.mean_lift_ms - median),
        best: vario(cell.best_lift_ms),
        flights: cell.n_flights,
        mins: num(cell.seconds / 60, 1),
      }))}
    />
  )
}

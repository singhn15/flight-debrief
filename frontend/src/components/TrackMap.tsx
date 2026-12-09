/** The ground track, coloured by vario, on a topographic base.
 *
 * Vario is a polarity measure — climbing or sinking, with "neither" in the
 * middle — so it gets the diverging treatment: two hues either side of a
 * neutral grey midpoint, never a rainbow. Climb reads blue, sink reads red,
 * and the scale strip beside the map labels both ends so the colour is
 * never the only cue.
 *
 * The default base layer is OpenTopoMap, which carries contour lines and
 * hill shading — for a paraglider the terrain *is* the context, since the
 * ridge shape explains where the lift was. Plain street tiles and satellite
 * imagery are available from the layer switcher.
 *
 * Plain Leaflet rather than a React wrapper: one effect, one map instance,
 * and no extra dependency to keep in step with React releases.
 */
import { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import type { FlightSeries, LiftOpportunity } from '../api'
import { metres, vario } from '../format'
import './charts.css'

/** Values beyond ±capMs are clamped so one strong surge doesn't flatten
 *  the rest of the track into the midpoint. */
const CAP_MS = 2.0

const BASE_LAYERS: Record<
  string,
  { url: string; attribution: string; maxZoom: number }
> = {
  'Topographic (contours)': {
    url: 'https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png',
    attribution:
      '© <a href="https://openstreetmap.org/copyright">OpenStreetMap</a>, SRTM | ' +
      'style: <a href="https://opentopomap.org">OpenTopoMap</a> (CC-BY-SA)',
    // OpenTopoMap renders to 17; asking for more gives blank tiles.
    maxZoom: 17,
  },
  Street: {
    url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    attribution: '© <a href="https://openstreetmap.org/copyright">OpenStreetMap</a>',
    maxZoom: 19,
  },
  Satellite: {
    url:
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/' +
      'MapServer/tile/{z}/{y}/{x}',
    attribution: 'Imagery © Esri, Maxar, Earthstar Geographics',
    maxZoom: 18,
  },
}

const DEFAULT_LAYER = 'Topographic (contours)'
const LAYER_STORAGE_KEY = 'fd-map-layer'

function isDark(): boolean {
  const stamped = document.documentElement.dataset.theme
  if (stamped === 'dark') return true
  if (stamped === 'light') return false
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false
}

function varioColor(value: number, dark: boolean): string {
  const climb = dark ? [57, 135, 229] : [42, 120, 214]
  const sink = dark ? [230, 103, 103] : [227, 73, 72]
  const neutral = dark ? [56, 56, 53] : [176, 175, 168]

  const t = Math.max(-1, Math.min(1, value / CAP_MS))
  const pole = t >= 0 ? climb : sink
  const mix = Math.abs(t)
  const channel = (i: number) =>
    Math.round(neutral[i] + (pole[i] - neutral[i]) * mix)
  return `rgb(${channel(0)},${channel(1)},${channel(2)})`
}

/** Fullscreen toggle as a Leaflet control.
 *
 * Uses the native Fullscreen API rather than a plugin. The map has to be
 * told to re-measure after the viewport changes, or it keeps drawing at the
 * old size and the tiles end up misaligned.
 */
function addFullscreenControl(map: L.Map, element: HTMLElement) {
  const Control = L.Control.extend({
    options: { position: 'topleft' as L.ControlPosition },
    onAdd() {
      const container = L.DomUtil.create(
        'div',
        'leaflet-bar leaflet-control fd-fullscreen',
      )
      const button = L.DomUtil.create('a', '', container) as HTMLAnchorElement
      button.href = '#'
      button.role = 'button'
      button.title = 'Full screen'
      button.setAttribute('aria-label', 'Toggle full screen map')
      button.innerHTML = expandIcon()

      L.DomEvent.on(button, 'click', (event) => {
        L.DomEvent.stop(event)
        if (document.fullscreenElement) {
          void document.exitFullscreen()
        } else {
          void element.requestFullscreen?.().catch(() => {
            // Some browsers refuse without a user gesture they recognise;
            // leaving the map at its inline size is an acceptable outcome.
          })
        }
      })
      return container
    },
  })
  const control = new Control()
  map.addControl(control)

  const onChange = () => {
    const full = document.fullscreenElement === element
    element.classList.toggle('map-fullscreen', full)
    const button = element.querySelector('.fd-fullscreen a')
    if (button) {
      button.innerHTML = full ? collapseIcon() : expandIcon()
      button.setAttribute('title', full ? 'Exit full screen' : 'Full screen')
    }
    // Let the CSS transition settle before re-measuring.
    requestAnimationFrame(() => map.invalidateSize())
  }

  document.addEventListener('fullscreenchange', onChange)
  return () => document.removeEventListener('fullscreenchange', onChange)
}

function expandIcon() {
  return (
    '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" ' +
    'fill="none" stroke="currentColor" stroke-width="1.6" ' +
    'stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M6 2H2v4M10 2h4v4M10 14h4v-4M6 14H2v-4"/></svg>'
  )
}

function collapseIcon() {
  return (
    '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" ' +
    'fill="none" stroke="currentColor" stroke-width="1.6" ' +
    'stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M2 6h4V2M14 6h-4V2M14 10h-4v4M2 10h4v4"/></svg>'
  )
}

/** Build the whole map: base layers, the coloured track, the markers and
 *  the controls. Returns the map and a teardown, or throws. */
export function buildMap(
  node: HTMLDivElement,
  series: FlightSeries,
  worked: LiftOpportunity[],
  missed: LiftOpportunity[],
): { map: L.Map; teardown: () => void } {
  const map = L.map(node, { zoomControl: true, attributionControl: true })

  // Fit the view BEFORE adding anything to it. A Leaflet map has no centre
  // or zoom until one is set, and adding a vector layer to a view-less map
  // throws from deep inside the renderer (Polyline._clipPoints reads the
  // pixel bounds, which do not exist yet).
  map.fitBounds(
    L.latLngBounds(
      series.lat.map((lat, i) => [lat, series.lon[i]] as [number, number]),
    ),
    { padding: [24, 24] },
  )

  // Base layers, with the last choice remembered.
  const layers: Record<string, L.TileLayer> = {}
  for (const [name, spec] of Object.entries(BASE_LAYERS)) {
    layers[name] = L.tileLayer(spec.url, {
      maxZoom: spec.maxZoom,
      attribution: spec.attribution,
    })
  }
  const stored = localStorage.getItem(LAYER_STORAGE_KEY)
  layers[stored && layers[stored] ? stored : DEFAULT_LAYER].addTo(map)
  L.control.layers(layers, undefined, { position: 'topright' }).addTo(map)
  map.on('baselayerchange', (event: L.LayersControlEvent) => {
    localStorage.setItem(LAYER_STORAGE_KEY, event.name)
  })

  const dark = isDark()

  // One polyline per sample pair, so each inherits its own vario colour.
  // A single multi-colour path isn't expressible in Leaflet, and at a few
  // thousand segments this stays smooth.
  const track = L.layerGroup().addTo(map)
  for (let i = 1; i < series.lat.length; i++) {
    L.polyline(
      [
        [series.lat[i - 1], series.lon[i - 1]],
        [series.lat[i], series.lon[i]],
      ],
      { color: varioColor(series.vario_ms[i], dark), weight: 3, opacity: 0.95 },
    ).addTo(track)
  }

  // Launch and landing, labelled rather than colour-coded.
  L.circleMarker([series.lat[0], series.lon[0]], {
    radius: 6,
    color: dark ? '#fff' : '#0b0b0b',
    weight: 2,
    fillColor: dark ? '#0ca30c' : '#006300',
    fillOpacity: 1,
  })
    .addTo(map)
    .bindTooltip('Launch')

  const last = series.lat.length - 1
  L.circleMarker([series.lat[last], series.lon[last]], {
    radius: 6,
    color: dark ? '#fff' : '#0b0b0b',
    weight: 2,
    fillColor: dark ? '#1a1a19' : '#fcfcfb',
    fillOpacity: 1,
  })
    .addTo(map)
    .bindTooltip('Landing')

  for (const opp of worked) {
    L.circleMarker([opp.lat, opp.lon], {
      radius: 7,
      color: dark ? '#1a1a19' : '#fcfcfb',
      weight: 2,
      fillColor: dark ? '#3987e5' : '#2a78d6',
      fillOpacity: 0.9,
    })
      .addTo(map)
      .bindTooltip(
        `Worked · ${opp.start_utc} · ${metres(opp.alt_change_m)} gained`,
      )
  }

  for (const opp of missed) {
    L.circleMarker([opp.lat, opp.lon], {
      radius: 7,
      color: dark ? '#1a1a19' : '#fcfcfb',
      weight: 2,
      fillColor: dark ? '#d95926' : '#eb6834',
      fillOpacity: 0.9,
    })
      .addTo(map)
      .bindTooltip(`Missed · ${opp.start_utc} · air ${vario(opp.airmass_lift_ms)}`)
  }

  const removeFullscreen = addFullscreenControl(map, node)

  return {
    map,
    teardown: () => {
      removeFullscreen()
      if (document.fullscreenElement === node) void document.exitFullscreen()
      map.remove()
    },
  }
}

export function TrackMap({
  series,
  worked,
  missed,
  highlightIdx,
}: {
  series: FlightSeries
  worked: LiftOpportunity[]
  missed: LiftOpportunity[]
  highlightIdx?: number | null
}) {
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<L.Map | null>(null)
  const markerRef = useRef<L.CircleMarker | null>(null)
  const [failure, setFailure] = useState<string | null>(null)

  useEffect(() => {
    const node = container.current
    if (!node || mapRef.current) return

    // A failure anywhere in the Leaflet setup must not unmount the flight
    // page around it: the numbers are useful with or without a map.
    let built: { map: L.Map; teardown: () => void }
    try {
      built = buildMap(node, series, worked, missed)
    } catch (err) {
      // Reported, not swallowed: a map that quietly shows a placeholder is
      // indistinguishable from one that never worked.
      console.error('track map could not be drawn', err)
      setFailure(err instanceof Error ? err.message : String(err))
      return
    }
    mapRef.current = built.map

    return () => {
      built.teardown()
      mapRef.current = null
      markerRef.current = null
    }
  }, [series, worked, missed])

  // Follow the barograph cursor with a marker on the track.
  useEffect(() => {
    const map = mapRef.current
    if (!map) return

    if (highlightIdx === null || highlightIdx === undefined) {
      markerRef.current?.remove()
      markerRef.current = null
      return
    }

    const i = nearestSample(series.source_index, highlightIdx)
    const position: [number, number] = [series.lat[i], series.lon[i]]
    if (markerRef.current) {
      markerRef.current.setLatLng(position)
    } else {
      markerRef.current = L.circleMarker(position, {
        radius: 6,
        color: isDark() ? '#fff' : '#0b0b0b',
        weight: 2,
        fillColor: isDark() ? '#1a1a19' : '#fcfcfb',
        fillOpacity: 1,
      }).addTo(map)
    }
  }, [highlightIdx, series])

  if (failure !== null) {
    return (
      <div className="map map-fallback">
        <div>
          <p>The map could not be drawn. The flight's numbers are unaffected.</p>
          <code>{failure}</code>
        </div>
      </div>
    )
  }

  return (
    <>
      <div
        className="map"
        ref={container}
        role="img"
        aria-label="Ground track coloured by climb rate on a topographic map, with launch, landing and lift encounters marked."
      />
      <VarioScale />
    </>
  )
}

function nearestSample(sourceIndex: number[], target: number): number {
  let lo = 0
  let hi = sourceIndex.length - 1
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (sourceIndex[mid] < target) lo = mid + 1
    else hi = mid
  }
  return lo
}

function VarioScale() {
  return (
    <div className="vario-scale">
      <span>sink {CAP_MS.toFixed(1)} m/s</span>
      <div
        className="vario-scale-bar"
        style={{
          background:
            'linear-gradient(to right, var(--sink), var(--neutral), var(--climb))',
        }}
        aria-hidden="true"
      />
      <span>climb {CAP_MS.toFixed(1)} m/s</span>
    </div>
  )
}

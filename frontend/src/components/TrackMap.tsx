/** The ground track, coloured by vario.
 *
 * Vario is a polarity measure — climbing or sinking, with "neither" in the
 * middle — so it gets the diverging treatment: two hues either side of a
 * neutral grey midpoint, never a rainbow. Climb reads blue, sink reads red,
 * and the scale strip beside the map labels both ends so the colour is
 * never the only cue.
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

/** Diverging ramp: climb pole, neutral midpoint, sink pole.
 *  Values beyond ±capMs are clamped so one strong surge doesn't flatten
 *  the rest of the track into the midpoint. */
const CAP_MS = 2.0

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
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    const node = container.current
    if (!node || mapRef.current) return

    let map: L.Map
    try {
      map = L.map(node, { zoomControl: true, attributionControl: true })
    } catch {
      setFailed(true)
      return
    }
    mapRef.current = map

    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '© OpenStreetMap contributors',
    }).addTo(map)

    const dark = isDark()

    // One polyline per sample pair, so each inherits its own vario colour.
    // A single multi-colour path isn't expressible in Leaflet, and at a few
    // thousand segments this stays smooth.
    for (let i = 1; i < series.lat.length; i++) {
      L.polyline(
        [
          [series.lat[i - 1], series.lon[i - 1]],
          [series.lat[i], series.lon[i]],
        ],
        {
          color: varioColor(series.vario_ms[i], dark),
          weight: 3,
          opacity: 0.95,
        },
      ).addTo(map)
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
      .bindTooltip('Launch', { permanent: false })

    const last = series.lat.length - 1
    L.circleMarker([series.lat[last], series.lon[last]], {
      radius: 6,
      color: dark ? '#fff' : '#0b0b0b',
      weight: 2,
      fillColor: dark ? '#1a1a19' : '#fcfcfb',
      fillOpacity: 1,
    })
      .addTo(map)
      .bindTooltip('Landing', { permanent: false })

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
        .bindTooltip(
          `Missed · ${opp.start_utc} · air ${vario(opp.airmass_lift_ms)}`,
        )
    }

    const bounds = L.latLngBounds(
      series.lat.map((lat, i) => [lat, series.lon[i]] as [number, number]),
    )
    map.fitBounds(bounds, { padding: [24, 24] })

    return () => {
      map.remove()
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

  if (failed) {
    return (
      <div className="map map-fallback">
        The map could not be initialised. The flight's numbers are unaffected.
      </div>
    )
  }

  return (
    <>
      <div
        className="map"
        ref={container}
        role="img"
        aria-label="Ground track coloured by climb rate, with launch, landing and lift encounters marked."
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

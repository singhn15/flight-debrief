/** Leaflet pieces shared by the track map and the lift map.
 *
 * Base layers default to OpenTopoMap: for a paraglider the terrain *is*
 * the context, since ridge shape explains where the lift was. Street and
 * satellite are available from the switcher, and the choice is remembered.
 */
import L from 'leaflet'

export const BASE_LAYERS: Record<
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

export const DEFAULT_LAYER = 'Topographic (contours)'
export const LAYER_STORAGE_KEY = 'fd-map-layer'

export function isDark(): boolean {
  const stamped = document.documentElement.dataset.theme
  if (stamped === 'dark') return true
  if (stamped === 'light') return false
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false
}

/** Fullscreen toggle as a Leaflet control.
 *
 * Uses the native Fullscreen API rather than a plugin. The map has to be
 * told to re-measure after the viewport changes, or it keeps drawing at the
 * old size and the tiles end up misaligned.
 */
export function addFullscreenControl(map: L.Map, element: HTMLElement) {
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

export function expandIcon() {
  return (
    '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" ' +
    'fill="none" stroke="currentColor" stroke-width="1.6" ' +
    'stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M6 2H2v4M10 2h4v4M10 14h4v-4M6 14H2v-4"/></svg>'
  )
}

export function collapseIcon() {
  return (
    '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" ' +
    'fill="none" stroke="currentColor" stroke-width="1.6" ' +
    'stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M2 6h4V2M14 6h-4V2M14 10h-4v4M2 10h4v4"/></svg>'
  )
}


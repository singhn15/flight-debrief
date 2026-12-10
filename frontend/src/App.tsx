/** App shell: hash routing, theme toggle, and the views.
 *
 * Hash routing rather than a router dependency — a handful of routes don't
 * justify one, and it survives being served from any path.
 */
import { useEffect, useState } from 'react'
import { FlightList } from './pages/FlightList'
import { FlightDetail } from './pages/FlightDetail'
import { Trends } from './pages/Trends'
import { LiftMap } from './pages/LiftMap'
import { Polar } from './pages/Polar'
import './App.css'

type Route =
  | { view: 'flights' }
  | { view: 'flight'; id: number }
  | { view: 'trends' }
  | { view: 'liftmap' }
  | { view: 'polar' }

function parseHash(): Route {
  // Views carry their settings as a query string (#/trends?group=month),
  // which the route itself must ignore.
  const hash = window.location.hash.split('?')[0].replace(/^#\/?/, '')
  if (hash === 'trends') return { view: 'trends' }
  if (hash === 'lift') return { view: 'liftmap' }
  if (hash === 'polar') return { view: 'polar' }
  const match = hash.match(/^flights\/(\d+)$/)
  if (match) return { view: 'flight', id: Number(match[1]) }
  return { view: 'flights' }
}

type Theme = 'system' | 'light' | 'dark'

function useTheme() {
  const [theme, setTheme] = useState<Theme>(
    () => (localStorage.getItem('fd-theme') as Theme | null) ?? 'system',
  )

  useEffect(() => {
    const root = document.documentElement
    if (theme === 'system') {
      delete root.dataset.theme
    } else {
      root.dataset.theme = theme
    }
    localStorage.setItem('fd-theme', theme)
  }, [theme])

  return { theme, setTheme }
}

export default function App() {
  const [route, setRoute] = useState<Route>(parseHash)
  const { theme, setTheme } = useTheme()

  useEffect(() => {
    const onChange = () => setRoute(parseHash())
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])

  function go(hash: string) {
    window.location.hash = hash
  }

  return (
    <div className="app">
      <nav className="nav">
        <a className="brand" href="#/" onClick={() => go('/')}>
          Flight&nbsp;Debrief
        </a>
        <div className="nav-links">
          <a
            href="#/"
            aria-current={
              route.view === 'flights' || route.view === 'flight'
                ? 'page'
                : undefined
            }
          >
            Flights
          </a>
          <a
            href="#/trends"
            aria-current={route.view === 'trends' ? 'page' : undefined}
          >
            Trends
          </a>
          <a
            href="#/lift"
            aria-current={route.view === 'liftmap' ? 'page' : undefined}
          >
            Lift map
          </a>
          <a
            href="#/polar"
            aria-current={route.view === 'polar' ? 'page' : undefined}
          >
            Polar
          </a>
        </div>
        <div className="toggle-group theme-toggle">
          {(['system', 'light', 'dark'] as Theme[]).map((option) => (
            <button
              key={option}
              aria-pressed={theme === option}
              onClick={() => setTheme(option)}
              title={`${option} theme`}
            >
              {option === 'system' ? 'Auto' : option === 'light' ? 'Light' : 'Dark'}
            </button>
          ))}
        </div>
      </nav>

      <main className="main">
        {route.view === 'flights' && (
          <FlightList onOpen={(id) => go(`/flights/${id}`)} />
        )}
        {route.view === 'flight' && (
          <FlightDetail
            key={route.id}
            flightId={route.id}
            onBack={() => go('/')}
          />
        )}
        {route.view === 'trends' && <Trends />}
        {route.view === 'liftmap' && <LiftMap />}
        {route.view === 'polar' && <Polar />}
      </main>

      <footer className="footer">
        Pressure altitude is ISA-referenced, so relative figures (gain, vario,
        glide ratio) are solid while absolute height above sea level is
        approximate. Lift inferred from a vario trace is a hint that air was
        rising, not proof it would have sustained a climb.
      </footer>
    </div>
  )
}

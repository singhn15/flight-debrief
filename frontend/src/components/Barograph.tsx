/** Height against time, with turns and lift encounters marked.
 *
 * One series (altitude), so no legend box is needed for it — the title
 * names it. The overlays each get a labelled legend entry, since those do
 * carry identity by colour.
 *
 * Inline SVG rather than a charting library: the shapes here are simple and
 * the overlay bands need exact control over how they align with the line.
 */
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'
import type { FlightSeries, LiftOpportunity, Segments } from '../api'
import { elapsed, metres, vario } from '../format'
import './charts.css'

const PAD = { top: 14, right: 16, bottom: 28, left: 52 }
const HEIGHT = 300

interface Band {
  from: number
  to: number
  kind: 'turn' | 'worked' | 'missed'
  label: string
}

export function Barograph({
  series,
  segments,
  worked,
  missed,
  highlightIdx,
  onHover,
}: {
  series: FlightSeries
  segments: Segments
  worked: LiftOpportunity[]
  missed: LiftOpportunity[]
  highlightIdx?: number | null
  onHover?: (sourceIndex: number | null) => void
}) {
  const clipId = useId()
  const svgRef = useRef<SVGSVGElement>(null)
  const [cursor, setCursor] = useState<number | null>(null)
  const [width, setWidth] = useState(900)

  const wrapRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return
    const node = wrapRef.current
    if (!node) return
    const observer = new ResizeObserver(([entry]) => {
      setWidth(Math.max(320, entry.contentRect.width))
    })
    observer.observe(node)
    return () => observer.disconnect()
  }, [])

  const plot = useMemo(() => {
    const innerW = width - PAD.left - PAD.right
    const innerH = HEIGHT - PAD.top - PAD.bottom
    const xs = series.elapsed_s
    const ys = series.alt_m
    const tMax = xs[xs.length - 1] || 1
    const lo = Math.min(...ys)
    const hi = Math.max(...ys)
    const span = Math.max(hi - lo, 20)
    const padY = span * 0.08
    const yLo = lo - padY
    const yHi = hi + padY

    const x = (t: number) => PAD.left + (t / tMax) * innerW
    const y = (alt: number) =>
      PAD.top + innerH - ((alt - yLo) / (yHi - yLo)) * innerH

    const path = xs
      .map((t, i) => `${i === 0 ? 'M' : 'L'}${x(t).toFixed(1)},${y(ys[i]).toFixed(1)}`)
      .join('')

    // Launch altitude reference: the line everything is judged against.
    const launchY = y(ys[0])

    const ticks: { value: number; y: number }[] = []
    const stepCandidates = [50, 100, 200, 250, 500, 1000]
    const step =
      stepCandidates.find((s) => (yHi - yLo) / s <= 6) ??
      stepCandidates[stepCandidates.length - 1]
    for (let v = Math.ceil(yLo / step) * step; v <= yHi; v += step) {
      ticks.push({ value: v, y: y(v) })
    }

    const xTicks: { value: number; x: number }[] = []
    const minutesTotal = tMax / 60
    const minStep =
      [1, 2, 5, 10, 15, 30, 60].find((s) => minutesTotal / s <= 8) ?? 60
    for (let m = 0; m * 60 <= tMax; m += minStep) {
      xTicks.push({ value: m * 60, x: x(m * 60) })
    }

    return { x, y, path, innerW, innerH, yLo, yHi, tMax, ticks, xTicks, launchY }
  }, [series, width])

  // Segment indices are into the full airborne series; source_index maps the
  // decimated chart samples back onto it.
  const toElapsed = useMemo(() => {
    const src = series.source_index
    const el = series.elapsed_s
    return (sourceIdx: number) => {
      let lo = 0
      let hi = src.length - 1
      while (lo < hi) {
        const mid = (lo + hi) >> 1
        if (src[mid] < sourceIdx) lo = mid + 1
        else hi = mid
      }
      return el[lo]
    }
  }, [series])

  const bands: Band[] = useMemo(() => {
    const result: Band[] = []
    for (const turn of segments.turns) {
      result.push({
        from: toElapsed(turn.start_idx),
        to: toElapsed(turn.end_idx),
        kind: 'turn',
        label: `Turn ${Math.round(turn.degrees_turned)}°`,
      })
    }
    for (const opp of worked) {
      result.push({
        from: toElapsed(opp.start_idx),
        to: toElapsed(opp.end_idx),
        kind: 'worked',
        label: `Worked +${opp.alt_change_m.toFixed(0)} m`,
      })
    }
    for (const opp of missed) {
      result.push({
        from: toElapsed(opp.start_idx),
        to: toElapsed(opp.end_idx),
        kind: 'missed',
        label: `Missed +${opp.airmass_lift_ms.toFixed(1)} m/s air`,
      })
    }
    return result
  }, [segments, worked, missed, toElapsed])

  const hoverIdx = useMemo(() => {
    if (cursor === null) return null
    const xs = series.elapsed_s
    let best = 0
    let bestDist = Infinity
    for (let i = 0; i < xs.length; i++) {
      const d = Math.abs(plot.x(xs[i]) - cursor)
      if (d < bestDist) {
        bestDist = d
        best = i
      }
    }
    return best
  }, [cursor, series, plot])

  const externalIdx = useMemo(() => {
    if (highlightIdx === null || highlightIdx === undefined) return null
    const target = toElapsed(highlightIdx)
    return series.elapsed_s.indexOf(target)
  }, [highlightIdx, series, toElapsed])

  const activeIdx = hoverIdx ?? (externalIdx !== null && externalIdx >= 0 ? externalIdx : null)

  function handleMove(event: ReactPointerEvent<SVGSVGElement>) {
    const rect = svgRef.current?.getBoundingClientRect()
    if (!rect) return
    const px = ((event.clientX - rect.left) / rect.width) * width
    if (px < PAD.left || px > width - PAD.right) {
      setCursor(null)
      onHover?.(null)
      return
    }
    setCursor(px)
    const xs = series.elapsed_s
    let best = 0
    let bestDist = Infinity
    for (let i = 0; i < xs.length; i++) {
      const d = Math.abs(plot.x(xs[i]) - px)
      if (d < bestDist) {
        bestDist = d
        best = i
      }
    }
    onHover?.(series.source_index[best])
  }

  function handleLeave() {
    setCursor(null)
    onHover?.(null)
  }

  const launchAlt = series.alt_m[0]

  return (
    <div className="chart-wrap" ref={wrapRef}>
      <svg
        ref={svgRef}
        className="chart"
        viewBox={`0 0 ${width} ${HEIGHT}`}
        width="100%"
        height={HEIGHT}
        role="img"
        aria-label={`Height against time. Launch at ${launchAlt.toFixed(0)} metres, ${bands.filter((b) => b.kind === 'turn').length} turns marked.`}
        onPointerMove={handleMove}
        onPointerLeave={handleLeave}
      >
        <defs>
          <clipPath id={clipId}>
            <rect
              x={PAD.left}
              y={PAD.top}
              width={plot.innerW}
              height={plot.innerH}
            />
          </clipPath>
        </defs>

        {/* Recessive grid */}
        {plot.ticks.map((tick) => (
          <g key={`y${tick.value}`}>
            <line
              x1={PAD.left}
              x2={width - PAD.right}
              y1={tick.y}
              y2={tick.y}
              className="grid"
            />
            <text x={PAD.left - 8} y={tick.y + 3.5} className="tick tick-y">
              {tick.value}
            </text>
          </g>
        ))}
        {plot.xTicks.map((tick) => (
          <text
            key={`x${tick.value}`}
            x={tick.x}
            y={HEIGHT - PAD.bottom + 16}
            className="tick tick-x"
          >
            {elapsed(tick.value)}
          </text>
        ))}

        <g clipPath={`url(#${clipId})`}>
          {/* Encounter and turn bands, behind the line */}
          {bands.map((band, i) => {
            const x1 = plot.x(band.from)
            const x2 = Math.max(plot.x(band.to), x1 + 1.5)
            return (
              <rect
                key={i}
                x={x1}
                width={x2 - x1}
                y={PAD.top}
                height={plot.innerH}
                className={`band band-${band.kind}`}
              >
                <title>{band.label}</title>
              </rect>
            )
          })}

          {/* Launch height reference */}
          <line
            x1={PAD.left}
            x2={width - PAD.right}
            y1={plot.launchY}
            y2={plot.launchY}
            className="ref-line"
          />

          <path d={plot.path} className="alt-line" />
        </g>

        <text
          x={width - PAD.right - 4}
          y={plot.launchY - 5}
          className="ref-label"
          textAnchor="end"
        >
          launch {launchAlt.toFixed(0)} m
        </text>

        {/* Axis */}
        <line
          x1={PAD.left}
          x2={width - PAD.right}
          y1={HEIGHT - PAD.bottom}
          y2={HEIGHT - PAD.bottom}
          className="axis"
        />

        {/* Crosshair */}
        {activeIdx !== null && (
          <g className="crosshair">
            <line
              x1={plot.x(series.elapsed_s[activeIdx])}
              x2={plot.x(series.elapsed_s[activeIdx])}
              y1={PAD.top}
              y2={HEIGHT - PAD.bottom}
            />
            <circle
              cx={plot.x(series.elapsed_s[activeIdx])}
              cy={plot.y(series.alt_m[activeIdx])}
              r={4.5}
              className="cursor-dot"
            />
          </g>
        )}
      </svg>

      {activeIdx !== null && (
        <Tooltip
          x={plot.x(series.elapsed_s[activeIdx])}
          width={width}
          rows={[
            ['Time', elapsed(series.elapsed_s[activeIdx])],
            ['Height', metres(series.alt_m[activeIdx])],
            [
              'vs launch',
              metres(series.alt_m[activeIdx] - launchAlt),
            ],
            ['Vario', vario(series.vario_ms[activeIdx])],
            ['Speed', `${series.speed_kmh[activeIdx].toFixed(0)} km/h`],
          ]}
        />
      )}
    </div>
  )
}

function Tooltip({
  x,
  width,
  rows,
}: {
  x: number
  width: number
  rows: [string, string][]
}) {
  const leftSide = x > width * 0.6
  return (
    <div
      className="chart-tooltip"
      style={{
        left: `${(x / width) * 100}%`,
        transform: leftSide ? 'translate(-100%, 0)' : 'translate(10px, 0)',
      }}
    >
      <dl>
        {rows.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd className="tnum">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

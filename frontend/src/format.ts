/** Formatting helpers.
 *
 * One rule throughout: a null metric renders as an em dash, never as zero.
 * "No turns to average" and "averaged zero" mean different things, and
 * collapsing them would quietly invent data.
 */

export const DASH = '–'

export function num(
  value: number | null | undefined,
  digits = 0,
  suffix = '',
): string {
  if (value === null || value === undefined || Number.isNaN(value)) return DASH
  return `${value.toFixed(digits)}${suffix}`
}

export function minutes(seconds: number | null | undefined, digits = 0): string {
  if (seconds === null || seconds === undefined) return DASH
  return `${(seconds / 60).toFixed(digits)} min`
}

export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return DASH
  const total = Math.round(seconds)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  if (h > 0) return `${h}h ${String(m).padStart(2, '0')}m`
  if (m > 0) return `${m}m ${String(s).padStart(2, '0')}s`
  return `${s}s`
}

export function km(metres: number | null | undefined, digits = 2): string {
  if (metres === null || metres === undefined) return DASH
  return `${(metres / 1000).toFixed(digits)} km`
}

export function metres(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined) return DASH
  return `${value.toFixed(digits)} m`
}

export function signedMetres(value: number | null | undefined): string {
  if (value === null || value === undefined) return DASH
  return `${value > 0 ? '+' : ''}${value.toFixed(0)} m`
}

export function percent(
  fraction: number | null | undefined,
  digits = 0,
): string {
  if (fraction === null || fraction === undefined || Number.isNaN(fraction))
    return DASH
  return `${(fraction * 100).toFixed(digits)}%`
}

/** For values the backend already expresses as 0-100. */
export function pct100(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined) return DASH
  return `${value.toFixed(digits)}%`
}

export function vario(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return DASH
  return `${value > 0 ? '+' : ''}${value.toFixed(digits)} m/s`
}

export function speed(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined) return DASH
  return `${value.toFixed(digits)} km/h`
}

export function degrees(value: number | null | undefined): string {
  if (value === null || value === undefined) return DASH
  return `${Math.round(value)}°`
}

/** 'HH:MM:SS' -> 'HH:MM'. */
export function hhmm(time: string | null | undefined): string {
  if (!time) return DASH
  return time.slice(0, 5)
}

export function shortDate(date: string | null | undefined): string {
  if (!date) return DASH
  const parsed = new Date(`${date}T00:00:00`)
  if (Number.isNaN(parsed.getTime())) return date
  return parsed.toLocaleDateString(undefined, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  })
}

/** Compass point for a bearing, so a wind direction reads at a glance. */
export function compass(bearing: number | null | undefined): string {
  if (bearing === null || bearing === undefined) return DASH
  const points = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']
  return points[Math.round(((bearing % 360) / 45)) % 8]
}

/** Elapsed seconds -> 'M:SS', for axis ticks on the barograph. */
export function elapsed(seconds: number): string {
  const m = Math.floor(seconds / 60)
  const s = Math.round(seconds % 60)
  return `${m}:${String(s).padStart(2, '0')}`
}

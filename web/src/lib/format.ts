import { type ClassValue, clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'

export const cn = (...inputs: ClassValue[]) => twMerge(clsx(inputs))
export const plural = (n: number, one: string, many = one + 's') => `${n.toLocaleString()} ${n === 1 ? one : many}`

export function ago(t: number) {
  const s = Math.max(0, Date.now() / 1000 - t)
  if (s < 45) return 'just now'
  for (const [n, u] of [[604800, 'week'], [86400, 'day'], [3600, 'hour'], [60, 'minute']] as const) {
    if (s < n * 0.75) continue
    const k = Math.max(1, Math.round(s / n))
    if (u === 'week' && k > 5) break
    return `${plural(k, u)} ago`
  }
  return new Date(t * 1000).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })
}
/** For a moment that is still to come. */
export function within(t: number) {
  const s = Math.max(60, t - Date.now() / 1000)
  return s < 5400 ? `in ${plural(Math.round(s / 60), 'minute')}` : s < 172_800 ? `in ${plural(Math.round(s / 3600), 'hour')}` : `in ${plural(Math.round(s / 86_400), 'day')}`
}
export function took(a: number | null, b: number | null) {
  if (!a) return ''
  const s = Math.max(0, Math.round((b || Date.now() / 1000) - a))
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`
}
export const size = (n: number | null) => (n == null ? '' : n < 1000 ? `${n} B` : n < 1e6 ? `${(n / 1000).toFixed(1)} KB` : `${(n / 1e6).toFixed(1)} MB`)
export const memory = (b: number) => (b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.round(b / 1e6)} MB`)
export const bare = (u: string) => u.replace(/^https?:\/\//, '').replace(/\/$/, '')

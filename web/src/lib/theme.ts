// Light, dark, or whatever this Mac is set to. public/theme.js does the same before the page is drawn.
import { useSyncExternalStore } from 'react'

export type Theme = 'auto' | 'light' | 'dark'
const KEY = 'nook-theme', subs = new Set<() => void>()
const now = (): Theme => { const t = localStorage.getItem(KEY); return t === 'light' || t === 'dark' ? t : 'auto' }

export function setTheme(t: Theme) {
  if (t === 'auto') localStorage.removeItem(KEY)
  else localStorage.setItem(KEY, t)
  document.documentElement.dataset.theme = t === 'auto' ? (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light') : t
  subs.forEach((f) => f())
}
const listen = (f: () => void) => { subs.add(f); addEventListener('storage', f); return () => { subs.delete(f); removeEventListener('storage', f) } } // storage: chosen in another tab
export const useTheme = () => useSyncExternalStore(listen, now)

import { useEffect, useState } from 'react'
import { Link, Outlet, ScrollRestoration, useLocation, useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, Archive, Boxes, ChevronRight, FolderGit2, Menu, Plus, Search, Smartphone, X } from 'lucide-react'
import { ahead, ApiError, q } from '../lib/api'
import { cn } from '../lib/format'
import { at } from '../lib/links'
import { PHONE } from '../lib/phone'
import { setTheme, useTheme, type Theme } from '../lib/theme'
import { RUN } from './status'
import { Button, Dialogs, Dot, Notice, Toasts } from './ui'
import { OpenDocker, usePageSaysIt } from './OpenDocker'
import { openPalette, usePaletteKey } from './Palette'

export function useTitle(t: string) { useEffect(() => { document.title = t ? `${t} · Nook` : 'Nook' }, [t]) }

const item = (on: boolean) => cn('flex h-9 items-center gap-2.5 rounded-lg px-2.5 text-[14px] font-medium transition-colors duration-100', on ? 'bg-run-soft text-run' : 'text-ink-secondary hover:bg-ink/5 hover:text-ink')

const THEMES: [Theme, string, string][] = [['auto', 'Auto', 'The same as this Mac'], ['light', 'Light', 'Always light'], ['dark', 'Dark', 'Always dark']]
function ThemeChoice() {
  const theme = useTheme()
  return (
    <fieldset className="flex rounded-lg bg-ink/5 p-0.5 text-xs font-medium"><legend className="sr-only">Theme</legend>
      {THEMES.map(([t, label, about]) => (
        <label key={t} title={about} className={cn('flex h-7 flex-1 cursor-pointer items-center justify-center rounded-md transition-colors focus-within:ring-2 focus-within:ring-brand-400', theme === t ? 'bg-surface text-ink shadow-sm dark:bg-border-strong/60' : 'text-ink-secondary hover:text-ink')}>
          <input type="radio" name="theme" value={t} checked={theme === t} onChange={() => setTheme(t)} className="sr-only" />{label}
        </label>
      ))}
    </fieldset>
  )
}

export default function Layout() {
  const client = useQueryClient(), here = useLocation(), go = useNavigate()
  const { data, error } = useQuery({ ...q.overview(), refetchInterval: 3000 })
  const { data: health } = useQuery({ ...q.status(), refetchInterval: 5000 })
  const [menu, setMenu] = useState(false), dockerSaid = usePageSaysIt()
  const [said, setSaid] = useState('')
  usePaletteKey()
  useEffect(() => { setMenu(false); const t = setTimeout(() => setSaid(document.title), 300); return () => clearTimeout(t) }, [here.pathname])

  // Reaching a link is enough to start loading its page, so it is ready by the time it is clicked.
  useEffect(() => {
    let last = ''
    const near = (e: Event) => {
      const a = (e.target as Element).closest?.<HTMLAnchorElement>('a[href^="/"]')
      if (!a || a.target || a.href === last) return
      last = a.href
      ahead(client, a.href).catch(() => {})
      setTimeout(() => { last = '' }, 1000)
    }
    for (const t of ['pointerover', 'pointerdown', 'focusin']) document.addEventListener(t, near, { passive: true })
    return () => { for (const t of ['pointerover', 'pointerdown', 'focusin']) document.removeEventListener(t, near) }
  }, [client])

  const part = here.pathname.split('/').filter(Boolean).map((s) => { try { return decodeURIComponent(s) } catch { return s } })
  const repo = part[0] === 'r' ? part[1] : undefined, offline = error instanceof ApiError && error.offline
  const nav = [['/', 'Repos', FolderGit2, !part.length], ['/runs', 'Runs', Activity, part[0] === 'runs' || part[0] === 'run'], ['/apps', 'Apps', Boxes, part[0] === 'apps'], ...(PHONE ? [] : [['/backup', 'Backup', Archive, part[0] === 'backup'], ['/phone', 'Phone', Smartphone, part[0] === 'phone']] as const)] as const

  return (
    <div className="min-h-screen lg:pl-56">
      <a href="#main" className="fixed left-3 top-[-4rem] z-50 rounded-lg bg-surface px-4 py-2 font-medium focus:top-3 focus:shadow-modal">Skip to content</a>
      {menu && <div className="fixed inset-0 z-30 bg-slate-950/50 lg:hidden" onClick={() => setMenu(false)} />}
      <nav aria-label="Main" className={cn('fixed inset-y-0 left-0 z-40 flex w-60 flex-col border-r bg-side transition-transform lg:w-56 lg:translate-x-0', menu ? 'translate-x-0' : 'max-lg:invisible max-lg:-translate-x-full')}>
        <div className="flex h-12 items-center border-b px-4">
          <Link to="/" className="flex items-center gap-2.5 rounded-lg text-sm font-bold tracking-tight text-ink" aria-label="Nook, home"><img src="/static/icon.svg" alt="" width="26" height="26" />Nook</Link>
          <button className="ml-auto text-ink-secondary lg:hidden" onClick={() => setMenu(false)} aria-label="Close the menu"><X className="h-4 w-4" /></button>
        </div>
        <div className="space-y-0.5 px-2 pt-3">
          {nav.map(([to, label, Icon, on]) => (
            <Link key={to} to={to} className={item(on)} aria-current={on ? 'page' : undefined}><Icon className="h-4 w-4" aria-hidden /><span className="flex-1">{label}</span>
              {to === '/apps' && !!health?.down && <span className="rounded-full bg-red-500 px-1.5 text-[12px] font-semibold leading-4 text-white" title={`${health.down} down`}>{health.down}<span className="sr-only"> down</span></span>}
              {to === '/backup' && health?.backup && <span className="grid h-4 w-4 place-items-center rounded-full bg-amber-400 text-[12px] font-bold leading-none text-slate-950" title={health.backup}>!<span className="sr-only"> {health.backup}</span></span>}</Link>
          ))}
        </div>
        <div className="flex items-center justify-between px-2 pb-1 pl-4 pt-5"><h2 className="text-xs font-semibold text-ink-muted">Your repos</h2><Link to="/new" aria-label="New repo" className="grid h-6 w-6 place-items-center rounded-md text-ink-secondary hover:bg-ink/5 hover:text-ink"><Plus className="h-3.5 w-3.5" /></Link></div>
        <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
          {data?.repos.map((r) => (
            <Link key={r.id} to={at(r.name)} className={item(r.name === repo)} aria-current={r.name === repo ? 'page' : undefined}><span className="grid w-4 place-items-center"><Dot tone={r.tests ? RUN[r.tests][1] : 'idle'} pulse={r.tests === 'running'} title={r.tests ? RUN[r.tests][0] : 'No runs'} className={r.tests ? '' : 'opacity-50'} /></span><span className="truncate">{r.name}</span></Link>
          ))}
        </div>
        <div className="space-y-2 border-t p-2 text-xs">
          {health && !health.docker && !dockerSaid && <div className="space-y-2 rounded-lg bg-warn-soft px-3 py-2.5 text-warn"><p>Docker isn't running. Docker jobs and apps need it.</p><OpenDocker menu /></div>}
          {health && health.free_gb < 10 && <p className="rounded-lg bg-warn-soft px-3 py-2.5 text-warn">Only {health.free_gb} GB of disk space is left.</p>}
          <ThemeChoice />
        </div>
      </nav>

      <header className="sticky top-0 z-20 flex h-12 items-center gap-3 border-b bg-surface/85 px-4 backdrop-blur sm:px-6 lg:px-8">
        <button className="text-ink-secondary lg:hidden" onClick={() => setMenu(true)} aria-label="Open the menu"><Menu className="h-5 w-5" /></button>
        <Crumbs part={part} />
        <button onClick={() => openPalette(go)} className="ml-auto flex h-8 flex-shrink-0 items-center gap-2 rounded-lg border bg-surface-subtle px-2.5 text-[14px] text-ink-muted transition-colors hover:border-border-strong hover:text-ink sm:w-52">
          <Search className="h-3.5 w-3.5" aria-hidden /><span className="hidden flex-1 text-left sm:block">Search</span><kbd className="hidden rounded border bg-surface px-1.5 font-sans text-[12px] sm:block">⌘K</kbd>
        </button>
      </header>
      {offline && <div className="px-4 pt-4 sm:px-6 lg:px-8"><Notice tone="bad" role="alert">{PHONE ? "Your phone can't reach Nook, so this page may be out of date. Check that your Mac is awake and that Tailscale is on." : <>Nook isn't running, so this page may be out of date. Start it with <code className="font-mono">./nook install</code> and it will reconnect.</>}</Notice></div>}
      <main id="main" tabIndex={-1} className="outline-none focus-visible:ring-0" onClick={(e) => {
        // links inside a README are plain ones: open them without reloading
        const a = (e.target as Element).closest<HTMLAnchorElement>('.md a[href^="/"]')
        if (a && !a.target && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) { e.preventDefault(); go(a.getAttribute('href')!) }
      }}><Outlet /></main>
      <div className="sr-only" aria-live="polite">{said}</div>
      <Dialogs /><Toasts /><ScrollRestoration />
    </div>
  )
}

const NAMES: Record<string, string> = { runs: 'Runs', run: 'Run', apps: 'Apps', backup: 'Backup', phone: 'Phone', new: 'New repo', commits: 'Commits', commit: 'Commit', pipelines: 'Pipelines', settings: 'Settings', file: 'Code', edit: 'Edit' }
function Crumbs({ part }: { part: string[] }) {
  const list: [string, string][] = []
  if (part[0] === 'r' && part[1]) {
    list.push(['Repos', '/'], [part[1], at(part[1])])
    if (part[2] === 'commit') list.push(['Commits', at(part[1], '/commits')], [part[3]?.slice(0, 7) ?? '', ''])
    else if (part[2]) list.push([NAMES[part[2]] ?? part[2], ''])
  } else if (part[0] === 'run') list.push(['Runs', '/runs'], ['Run', ''])
  else if (part[0] === 'apps' && part[1] === 'links') list.push(['Apps', '/apps'], ['Public links', ''])
  else list.push([part[0] ? NAMES[part[0]] ?? 'Not found' : 'Repos', ''])
  return (
    <nav aria-label="Where you are" className="flex min-w-0 items-center gap-1 text-[14px]">
      {list.map(([t, to], i) => <span key={i} className="flex min-w-0 items-center gap-1">{i > 0 && <ChevronRight className="h-3.5 w-3.5 flex-shrink-0 text-border-strong" aria-hidden />}{i < list.length - 1 ? <Link to={to} className="truncate text-ink-muted transition-colors hover:text-ink">{t}</Link> : <span className="truncate font-medium">{t}</span>}</span>)}
    </nav>
  )
}

export function NotFound() {
  useTitle('Not found')
  return <div className="mx-auto max-w-6xl p-8 text-center"><h1 className="mb-2 mt-16 text-lg font-semibold">There is no page at this address</h1><Link to="/"><Button tabIndex={-1}>Go to your repos</Button></Link></div>
}

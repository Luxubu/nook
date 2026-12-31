// ⌘K: jump to any repo, run or app by typing part of its name.
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, type NavigateFunction } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { AppWindow, Activity, Archive, Boxes, CornerDownLeft, ExternalLink, FolderGit2, GitBranch, GitCommitHorizontal, Moon, Plus, Search, Settings, Smartphone, Workflow, type LucideIcon } from 'lucide-react'
import { q } from '../lib/api'
import { bare, cn } from '../lib/format'
import { at } from '../lib/links'
import { PHONE } from '../lib/phone'
import { RUN, WATCH } from './status'
import { anyOpen, open } from './ui'
import { setTheme } from '../lib/theme'

interface Entry { id: string; group: string; label: string; note?: string; icon: LucideIcon; go: string | (() => void); more?: boolean }

export const openPalette = (go: NavigateFunction) => open((close) => <Palette go={go} close={close} />, 'mt-[12vh] max-w-xl')
export function usePaletteKey() {
  const go = useNavigate()
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === 'k') { e.preventDefault(); if (!anyOpen()) openPalette(go) } }
    addEventListener('keydown', key)
    return () => removeEventListener('keydown', key)
  }, [go])
}

function Palette({ go, close }: { go: NavigateFunction; close: () => void }) {
  const { data } = useQuery(q.overview()), { data: watch } = useQuery(q.watch())
  const [text, setText] = useState(''), [on, setOn] = useState(0)
  const list = useRef<HTMLUListElement>(null)
  const all = useMemo<Entry[]>(() => {
    const out: Entry[] = []
    for (const r of data?.repos ?? []) out.push({ id: 'r' + r.id, group: 'Repos', label: r.name, note: r.description, icon: FolderGit2, go: at(r.name) })
    for (const r of data?.repos ?? []) for (const [page, name, icon] of [['/commits', 'Commits', GitCommitHorizontal], ['/branches', 'Branches', GitBranch], ['/pipelines', 'Pipelines', Workflow], ['/settings', 'Settings', Settings]] as const) out.push({ id: r.id + page, group: 'In your repos', label: `${r.name} ${name}`, icon, go: at(r.name, page), more: true })
    for (const w of watch?.items ?? []) {
      if (w.hidden) continue
      const url = w.url ?? (!PHONE && w.state === 'up' && w.ports?.[0] ? `http://localhost:${w.ports[0]}` : null)
      out.push({ id: w.key, group: 'Apps', label: w.name, note: url ? `Open ${bare(url)}` : WATCH[w.state][0], icon: url ? ExternalLink : Boxes, go: url ? () => window.open(url, '_blank', 'noopener') : '/apps', more: w.state === 'stopped' })
    }
    for (const p of watch?.programs ?? []) out.push({ id: p.key, group: 'Apps', label: p.name, note: p.state === 'stopped' ? 'Open when needed' : 'Running', icon: AppWindow, go: '/apps' })
    for (const r of data?.runs ?? []) out.push({ id: 'u' + r.id, group: 'Recent runs', label: r.message, note: `${r.repo} #${r.number}, ${RUN[r.status][0].toLowerCase()}`, icon: Activity, go: `/run/${r.id}` })
    out.push({ id: 'p1', group: 'Go to', label: 'Repos', icon: FolderGit2, go: '/' }, { id: 'p2', group: 'Go to', label: 'Runs', icon: Activity, go: '/runs' }, { id: 'p3', group: 'Go to', label: 'Apps', icon: Boxes, go: '/apps' }, { id: 'p6', group: 'Go to', label: 'Backup', icon: Archive, go: '/backup' },
      { id: 'p4', group: 'Go to', label: 'New repo', icon: Plus, go: '/new' }, ...([['auto', 'Automatic theme'], ['light', 'Light theme'], ['dark', 'Dark theme']] as const).map(([t, label]) => ({ id: 'theme-' + t, group: 'Theme', label, icon: Moon, go: () => setTheme(t), more: true })))
    return PHONE ? out.filter((e) => typeof e.go !== 'string' || !/^\/(new|backup)$|^\/r\/[^/]+\/settings$/.test(e.go)) : out.concat({ id: 'p7', group: 'Go to', label: 'Phone', icon: Smartphone, go: '/phone' })
  }, [data, watch])
  const words = text.toLowerCase().split(/\s+/).filter(Boolean)
  const hits = all.filter((e) => (words.length ? words.every((w) => `${e.label} ${e.note ?? ''}`.toLowerCase().includes(w)) : !e.more)).slice(0, 40)
  const now = Math.min(on, hits.length - 1)
  useEffect(() => { list.current?.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' }) }, [now, text])
  const run = (e?: Entry) => { if (!e) return; close(); if (typeof e.go === 'string') go(e.go); else e.go() }
  return (
    <div>
      <div className="flex items-center gap-3 border-b px-4"><Search className="h-4 w-4 text-ink-muted" aria-hidden />
        <input autoFocus role="combobox" aria-expanded aria-controls="found" aria-activedescendant={hits[now] && 'f' + now} aria-label="Search repos, runs and apps" placeholder="Search repos, runs and apps" autoComplete="off" spellCheck={false} value={text}
          className="h-12 flex-1 bg-transparent text-base outline-none placeholder:text-ink-muted focus-visible:ring-0"
          onChange={(e) => { setText(e.target.value); setOn(0) }}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') { e.preventDefault(); setOn((now + 1) % (hits.length || 1)) }
            else if (e.key === 'ArrowUp') { e.preventDefault(); setOn((now - 1 + hits.length) % (hits.length || 1)) }
            else if (e.key === 'Enter') { e.preventDefault(); run(hits[now]) }
          }} /></div>
      <ul id="found" ref={list} role="listbox" aria-label="Results" className="max-h-[50vh] overflow-y-auto p-2">
        {hits.map((e, i) => (
          <li key={e.id} role="presentation">
            {e.group !== hits[i - 1]?.group && <div className="px-2.5 pb-1 pt-2.5 text-[12px] font-semibold text-ink-muted" aria-hidden>{e.group}</div>}
            <div id={'f' + i} role="option" aria-selected={i === now} onMouseMove={() => i !== now && setOn(i)} onClick={() => run(e)} className={cn('flex h-9 cursor-pointer items-center gap-3 rounded-lg px-2.5', i === now && 'bg-run-soft')}>
              <e.icon className="h-4 w-4 flex-shrink-0 text-ink-muted" aria-hidden /><span className="truncate font-medium">{e.label}</span><span className="min-w-0 flex-1 truncate text-[14px] text-ink-muted">{e.note}</span>{i === now && <CornerDownLeft className="h-3.5 w-3.5 text-ink-muted" aria-hidden />}
            </div>
          </li>
        ))}
        {!hits.length && <li className="px-3 py-8 text-center text-ink-muted">Nothing matches “{text}”.</li>}
      </ul>
    </div>
  )
}

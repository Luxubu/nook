import { memo, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ChevronDown, GitCommitHorizontal } from 'lucide-react'
import { type DiffFile, q, shaOf } from '../lib/api'
import { at } from '../lib/links'
import { cn, plural } from '../lib/format'
import { useTitle } from '../components/Layout'
import { Mark, RunRow, Sha } from '../components/status'
import { Badge, button, Card, Empty, Loading, Mono, Problem, Row, Sub, When } from '../components/ui'
import { Path, RefPicker } from './Code'
import { useRepo } from './Repo'

export function Pager({ d }: { d: { page: number; more: boolean } }) {
  const [query] = useSearchParams()
  if (d.page < 2 && !d.more) return null
  const to = (n: number) => { const p = new URLSearchParams(query); if (n > 1) p.set('page', String(n)); else p.delete('page'); return `?${p}` }
  return <nav aria-label="Pages" className="flex gap-2">{d.page > 1 && <Link className={button('outline')} to={to(d.page - 1)}>Newer</Link>}{d.more && <Link className={button('outline')} to={to(d.page + 1)}>Older</Link>}</nav>
}

export function CommitsPage() {
  const r = useRepo(), [query] = useSearchParams(), refName = query.get('ref'), path = query.get('path') ?? '', page = query.get('page') ?? ''
  useTitle(`Commits · ${r.name}`)
  const { data: d, error } = useQuery({ ...q.commits(r.name, shaOf(r, refName), path, page), enabled: !r.empty, refetchInterval: 4000 })
  if (r.empty) return <Empty title="No commits yet" icon={GitCommitHorizontal}><Link className="link" to={at(r.name)}>See how to push your code</Link></Empty>
  const days: [string, NonNullable<typeof d>['commits']][] = []
  for (const c of d?.commits ?? []) {
    const day = new Date(c.time * 1000).toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' })
    if (days.at(-1)?.[0] !== day) days.push([day, []])
    days.at(-1)![1].push(c)
  }
  return (
    <>
      <div className="flex flex-wrap items-center gap-3"><RefPicker r={r} page="/commits" path={path} />{path && <Path repo={r.name} refName={refName} path={path} />}</div>
      {!d ? error ? <Problem error={error} /> : <Loading rows={10} /> : <>
        {days.map(([day, list]) => (
          <div key={day} className="space-y-2"><h2 className="text-[13px] font-medium text-ink-muted">{day}</h2>
            <Card><ul>{list.map((c) => <Row key={c.sha} className="py-2.5">{c.run ? <Link to={`/run/${c.run.id}`} className="rounded-full"><Mark s={c.run.status} /></Link> : <GitCommitHorizontal className="h-4 w-4 text-border-strong" aria-hidden />}<div className="min-w-0 flex-1"><Link className="quiet block truncate font-medium" to={at(r.name, `/commit/${c.sha}`)}>{c.subject}</Link><Sub><span>{c.author}</span><When t={c.time} /></Sub></div><Sha repo={r.name} sha={c.sha} /></Row>)}</ul></Card></div>
        ))}
        <Pager d={d} />
      </>}
    </>
  )
}

export function CommitPage() {
  const r = useRepo(), sha = useParams().sha!
  const { data: c, error } = useQuery({ ...q.commit(r.name, sha), refetchInterval: 4000 })
  useTitle(c ? `${c.subject} · ${r.name}` : r.name)
  if (!c) return error ? <Problem error={error} /> : <Loading rows={10} />
  return (
    <>
      <div className="space-y-2">
        <h2 className="text-lg font-semibold tracking-tight">{c.subject}</h2>
        {c.body && <pre className="whitespace-pre-wrap font-sans leading-6 text-ink-secondary [overflow-wrap:anywhere]">{c.body}</pre>}
        <Sub><span>{c.author}</span><When t={c.time} /><Mono>{c.sha.slice(0, 12)}</Mono><Link className="quiet" to={at(r.name, '', { ref: c.sha })}>Browse code at this point</Link></Sub>
      </div>
      {c.runs.length > 0 && <Card><ul>{c.runs.map((x) => <RunRow key={x.id} r={x} repo={false} />)}</ul></Card>}
      <Changes files={c.files} id={c.sha} />
    </>
  )
}
export function Changes({ files, id }: { files: DiffFile[]; id: string }) {
  const adds = files.reduce((n, f) => n + f.adds, 0), dels = files.reduce((n, f) => n + f.dels, 0)
  return (
    <>
      <p className="font-medium">{plural(files.length, 'file')} changed <span className="text-ok">+{adds}</span> <span className="text-bad">−{dels}</span></p>
      {files.map((f) => <Diff key={id + f.path} f={f} start={files.length <= 40} />)}
    </>
  )
}
// Drawn once: the numbers and the text are single blocks, so a long change stays quick.
const Diff = memo(({ f, start }: { f: DiffFile; start: boolean }) => {
  const [on, setOn] = useState(start) // with very many files, open the ones you want
  return (
    <Card>
      <button type="button" aria-expanded={on} onClick={() => setOn(!on)} className={cn('flex w-full items-center gap-2.5 bg-surface-subtle px-4 py-2.5 text-left focus-visible:ring-inset', on && 'border-b')}>
        <ChevronDown className={cn('h-4 w-4 flex-shrink-0 text-ink-muted transition-transform', !on && '-rotate-90')} aria-hidden /><Mono className="min-w-0 flex-1 text-[13px] font-medium [overflow-wrap:anywhere]">{f.old && `${f.old} → `}{f.path}</Mono>
        {f.status !== 'modified' && <Badge tone={f.status === 'deleted' ? 'bad' : 'idle'}>{f.status}</Badge>}<span className="text-xs tabular-nums"><span className="text-ok">+{f.adds}</span> <span className="text-bad">−{f.dels}</span></span>
      </button>
      {on && (f.binary ? <p className="px-4 py-3 text-ink-muted">This file isn't text.</p> : f.lines.length ? (
        <div className="code" tabIndex={0} role="region" aria-label={`Changes in ${f.path}`}><table className="min-w-full border-collapse"><tbody>{f.lines.map(([k, a, b, t], i) => k === '@'
          ? <tr key={i} className="bg-run-soft/60 text-run"><td colSpan={2} /><td className="whitespace-pre px-3">{t || '…'}</td></tr>
          : <tr key={i} className={k === '+' ? 'bg-ok-soft/60' : k === '-' ? 'bg-bad-soft/60' : ''}><td className="w-12 select-none px-2 text-right text-ink-muted">{a}</td><td className="w-12 select-none px-2 text-right text-ink-muted">{b}</td><td className="whitespace-pre px-3"><span className={cn('mr-2 select-none', k === '+' ? 'text-ok' : 'text-bad')}>{k}</span>{t}</td></tr>)}</tbody></table></div>
      ) : <p className="px-4 py-3 text-ink-muted">No text changes.</p>)}
      {on && f.cut && <p className="border-t px-4 py-3 text-ink-muted">The rest of this change is too long to show.</p>}
    </Card>
  )
}, (a, b) => a.f.path === b.f.path && a.f.lines.length === b.f.lines.length)

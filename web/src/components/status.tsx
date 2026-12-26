// How runs, jobs and apps look, wherever they appear.
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { CheckCircle2, Clock, GitBranch, GitCommitHorizontal, Loader2, MinusCircle, XCircle, type LucideIcon } from 'lucide-react'
import { get, type AppBrief, type AppStatus, type JobBrief, type Run, type RunStatus, type WatchState } from '../lib/api'
import { cn, took } from '../lib/format'
import { ansi, type Ink } from '../lib/ansi'
import { at } from '../lib/links'
import { Badge, Button, Dot, Mono, open, Out, Row, Sheet, Sub, type Tone, When } from './ui'

export const RUN: Record<RunStatus, [string, Tone, LucideIcon]> = {
  queued: ['Waiting', 'idle', Clock], running: ['Running', 'run', Loader2], success: ['Passed', 'ok', CheckCircle2],
  failed: ['Failed', 'bad', XCircle], cancelled: ['Cancelled', 'idle', MinusCircle], skipped: ['Skipped', 'idle', MinusCircle],
}
export const APP: Record<AppStatus, [string, Tone]> = { running: ['Live', 'ok'], deploying: ['Updating', 'run'], stopped: ['Stopped', 'idle'], crashed: ['Crashed', 'bad'], failed: ['Not live', 'bad'], new: ['First deploy', 'run'] }
export const WATCH: Record<WatchState, [string, Tone]> = { up: ['Running', 'ok'], down: ['Down', 'bad'], updating: ['Updating', 'run'], stopped: ['Not running', 'idle'], unknown: ["Can't tell", 'idle'] }
export const EVENT = { push: 'Push', manual: 'Started by you', schedule: 'Schedule', rerun: 'Run again' }
const INK: Record<Tone, string> = { ok: 'text-ok', bad: 'text-bad', warn: 'text-warn', run: 'text-run', idle: 'text-ink-muted' }
export const over = (s: RunStatus) => s !== 'queued' && s !== 'running'

export function Mark({ s, label = RUN[s][0], className }: { s: RunStatus; label?: string; className?: string }) {
  const [, tone, Icon] = RUN[s]
  return <span title={label} className={cn('inline-flex flex-shrink-0', INK[tone], className)}><Icon className={cn('h-4 w-4', s === 'running' && 'animate-spin')} aria-hidden /><span className="sr-only">{label}</span></span>
}
export const RunBadge = ({ s }: { s: RunStatus }) => <Badge tone={RUN[s][1]}><Dot tone={RUN[s][1]} pulse={s === 'running'} className="h-1.5 w-1.5" />{RUN[s][0]}</Badge>
export const AppBadge = ({ s }: { s: AppStatus }) => <Badge tone={APP[s][1]}><Dot tone={APP[s][1]} pulse={s === 'deploying' || s === 'new'} className="h-1.5 w-1.5" />{APP[s][0]}</Badge>
export const Sha = ({ repo, sha }: { repo: string; sha: string }) => <Link className="quiet font-mono text-xs" to={at(repo, `/commit/${sha}`)}>{sha.slice(0, 7)}</Link>
export const AppLink = ({ port }: { port: number }) => <Out href={`http://localhost:${port}`}>localhost:{port}</Out>

/** How an app is, by what Nook saw when it last looked: one that runs can still give no answer, and one that seems to have crashed may only be waiting for Docker. */
const how = (a: AppBrief): [string, Tone] => a.seen === 'unknown' && ['running', 'crashed'].includes(a.status) ? ['Off for now', 'idle'] : a.seen === 'down' && a.status === 'running' ? WATCH.down : APP[a.status]

/** The same as Track in a few words when all is well. The steps are only worth showing when one is busy or failed. */
export function Health({ runs, apps }: { runs: Run[]; apps: AppBrief[] }) {
  if (runs.some((r) => r.status !== 'success') || apps.some((a) => !['ok', 'idle'].includes(how(a)[1]))) return <Track runs={runs} apps={apps} />
  return (
    <ul aria-label="State" className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[14px] font-medium text-ink-secondary">
      {apps.map((a) => <li key={a.id} className="inline-flex items-center gap-1.5"><Dot tone={how(a)[1]} />{how(a)[0]}{how(a)[1] === 'ok' && <AppLink port={a.port} />}</li>)}
      {!apps.length && <li><Link to={`/run/${runs[0].id}`} className="quiet inline-flex items-center gap-1.5"><Mark s="success" label="" />Passed</Link></li>}
    </ul>
  )
}

/** How a repo's pipelines last went on its main branch, and its apps. */
export function Track({ runs, apps = [] }: { runs: Run[]; apps?: AppBrief[] }) {
  if (runs.length < 2) return <Line run={runs[0] ?? null} apps={apps} />
  // Several pipelines don't follow one another, so there is no line between them.
  return (
    <ul aria-label="Pipelines" className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[14px] font-medium">
      {runs.map((r) => <li key={r.id}><Link to={`/run/${r.id}`} className={cn('quiet inline-flex items-center gap-1.5', r.status === 'failed' && 'text-bad')}><Mark s={r.status} />{r.name}</Link></li>)}
      {apps.map((a) => <li key={'a' + a.id}><App a={a} /></li>)}
    </ul>
  )
}
const App = ({ a }: { a: AppBrief }) => <span className="inline-flex items-center gap-1.5"><Dot tone={how(a)[1]} pulse={a.status === 'deploying'} title={how(a)[0]} />{how(a)[1] === 'bad' && <span className="text-bad" aria-hidden>{how(a)[0]}</span>}<AppLink port={a.port} /><span className="sr-only">: {how(a)[0]}</span></span>
/** From commit to jobs to the live app, in one line. */
function Line({ run, apps }: { run: Run | null; apps: AppBrief[] }) {
  const steps: React.ReactNode[] = []
  if (run) {
    steps.push(<span className="inline-flex items-center gap-1.5 text-ink-secondary"><GitCommitHorizontal className="h-4 w-4" aria-hidden /><Mono>{run.sha.slice(0, 7)}</Mono></span>)
    for (const j of run.jobs ?? []) steps.push(<span className="inline-flex items-center gap-1.5"><Mark s={j.status} />{j.name}</span>)
    if (!run.jobs?.length) steps.push(<span className="inline-flex items-center gap-1.5 text-bad"><Mark s="failed" />Can't read the file</span>)
  }
  for (const a of apps) steps.push(<App a={a} />)
  return <ol aria-label="Pipeline" className="flex flex-wrap items-center gap-y-2 text-[14px] font-medium">{steps.map((s, i) => <li key={i} className="flex items-center">{i > 0 && <span className="mx-2 h-px w-3 bg-border-strong" aria-hidden />}{s}</li>)}</ol>
}

/** Time so far, counting while it runs. */
export function Took({ from, to }: { from: number | null; to: number | null }) {
  const [, tick] = useState(0), live = !!from && !to
  useEffect(() => { if (!live) return; const t = setInterval(() => tick((n) => n + 1), 1000); return () => clearInterval(t) }, [live])
  return <span className="tabular-nums">{took(from, to)}</span>
}

export function RunRow({ r, repo = true }: { r: Run; repo?: boolean }) {
  return (
    <Row>
      <Mark s={r.status} />
      <div className="min-w-0 flex-1">
        <Link to={`/run/${r.id}`} className="quiet block truncate font-medium">{r.message || r.name}</Link>
        <Sub>{repo && <Link className="quiet" to={at(r.repo)}>{r.repo}</Link>}<span>{r.name} #{r.number}</span><span>{EVENT[r.event]}</span><span><GitBranch className="mr-1 inline h-3 w-3" aria-hidden />{r.branch}</span></Sub>
      </div>
      <div className="hidden text-right text-[14px] text-ink-muted sm:block"><When t={r.created} /><div><Took from={r.started} to={r.finished} /></div></div>
    </Row>
  )
}

/** The jobs as a diagram: columns by what each one waits for. */
export function Graph({ jobs, picked, pick }: { jobs: (Pick<JobBrief, 'key' | 'name'> & Partial<JobBrief> & { needs: string[] })[]; picked?: number; pick?: (id: number) => void }) {
  const W = 236, H = 52, w = 196, h = 40
  const by = Object.fromEntries(jobs.map((j) => [j.key, j])), col: Record<string, number> = {}, rows: number[] = [], pos: Record<string, [number, number]> = {}
  const depth = (k: string): number => (col[k] ??= by[k].needs.length ? 1 + Math.max(...by[k].needs.map(depth)) : 0)
  for (const j of jobs) { const c = depth(j.key); rows[c] = (rows[c] || 0) + 1; pos[j.key] = [c * W, (rows[c] - 1) * H] }
  const node = 'absolute flex items-center gap-2 rounded-lg border bg-surface px-3 text-left text-[14px] font-medium shadow-card'
  return (
    <div className="overflow-x-auto p-1">
      <div className="relative" style={{ width: rows.length * W - (W - w), height: Math.max(...rows) * H - (H - h) }}>
        <svg className="absolute inset-0 h-full w-full overflow-visible" aria-hidden>
          {jobs.flatMap((j) => j.needs.map((n) => {
            const [x1, y1] = pos[n], [x2, y2] = pos[j.key], a = x1 + w, b = y1 + h / 2, d = y2 + h / 2
            return <path key={n + j.key} d={`M${a} ${b}C${a + 20} ${b} ${x2 - 20} ${d} ${x2} ${d}`} fill="none" strokeWidth={1.5} className="stroke-border-strong" />
          }))}
        </svg>
        {jobs.map((j) => {
          const place = { left: pos[j.key][0], top: pos[j.key][1], width: w, height: h }
          const inside = <>{j.status ? <Mark s={j.status} /> : <Dot tone="idle" />}<span className="min-w-0 flex-1 truncate" title={j.name}>{j.name}</span>{j.started && <span className="text-xs font-normal text-ink-muted"><Took from={j.started} to={j.finished ?? null} /></span>}</>
          return pick && j.id ? <button key={j.key} type="button" aria-pressed={picked === j.id} onClick={() => pick(j.id!)} style={place} className={cn(node, 'transition-colors hover:border-brand-400', picked === j.id && 'border-brand-500 ring-1 ring-brand-500')}>{inside}</button>
            : <div key={j.key} style={place} className={node}>{inside}</div>
        })}
      </div>
    </div>
  )
}

/** A step's output, read as it is written. Drawn directly, so that thousands of lines stay quick. */
export function StepLog({ id, name }: { id: number; name: string }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const box = ref.current!
    let alive = true, offset = 0, tail = '', count = 0, timer: ReturnType<typeof setTimeout>
    const state: Ink = {}
    box.replaceChildren()
    const pull = async () => {
      let done = false
      try {
        for (let more = true; more && alive; ) {
          const d = await get<{ text: string; offset: number; done: boolean }>(`/steps/${id}/log?offset=${offset}`)
          if (!alive) return
          const grew = d.offset > offset, lines = (tail + d.text).split('\n'), stick = box.scrollHeight - box.scrollTop - box.clientHeight < 40, part = document.createDocumentFragment()
          offset = d.offset; done = d.done; tail = lines.pop()!
          for (const l of done && tail ? [...lines, tail] : lines) { part.append(ansi(l, state)); count++ }
          box.append(part)
          for (; count > 5000; count--) box.firstChild!.remove()
          if (stick) box.scrollTop = box.scrollHeight
          if (done && !count) box.textContent = 'This step printed nothing.'
          more = grew && !done && d.text.length > 100_000
        }
      } catch { /* Nook may be restarting: try again below */ }
      if (alive && !done) timer = setTimeout(pull, document.hidden ? 3000 : 500)
    }
    pull()
    return () => { alive = false; clearTimeout(timer) }
  }, [id])
  return <div ref={ref} className="term max-h-[34rem] px-4 py-3" tabIndex={0} role="log" aria-label={`Output of ${name}`} aria-live="off" />
}

export function showLog(name: string, text: string) {
  return open((close) => <Sheet title={`${name} logs`} foot={<Button onClick={() => close()}>Close</Button>}><Text text={text} /></Sheet>, 'max-w-4xl')
}
function Text({ text }: { text: string }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const box = ref.current!, state: Ink = {}
    if (!text.trim()) box.textContent = "This app hasn't printed anything."
    else box.replaceChildren(...text.replace(/\n$/, '').split('\n').map((l) => ansi(l, state)))
    box.scrollTop = box.scrollHeight
  }, [text])
  return <div ref={ref} className="term max-h-[60vh] rounded-lg px-4 py-3" tabIndex={0} />
}

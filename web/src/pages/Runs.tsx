import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, ChevronRight, GitBranch, Play, Plus, RotateCcw, Square, Workflow } from 'lucide-react'
import { api, enc, type Job, type Pipeline, q, type RunFull, type Step, type Tests } from '../lib/api'
import { at } from '../lib/links'
import { cn } from '../lib/format'
import { PHONE } from '../lib/phone'
import { useTitle } from '../components/Layout'
import { EVENT, Graph, Mark, over, RunBadge, RunRow, Sha, StepLog, Took } from '../components/status'
import { Act, button, Card, Empty, H2, Head, Loading, Mono, Notice, Out, Page, Problem, Row, Sub, toast, When } from '../components/ui'
import { Pager } from './Commits'
import { useRepo } from './Repo'

const describe = (on: Pipeline['on']) => [
  on.push && (on.push.branches.length ? `Runs on push to ${on.push.branches.join(', ')}` : 'Runs on every push') + (on.push.paths?.length ? ` that changes ${on.push.paths.join(' or ')}` : ''), on.schedule && `Schedule: ${on.schedule.join('; ')}`,
].filter(Boolean).join('. ') || 'Runs when you press Run'

export function PipelinesPage() {
  const r = useRepo(), go = useNavigate(), page = useSearchParams()[0].get('page') ?? ''
  useTitle(`Pipelines · ${r.name}`)
  const { data: w, error } = useQuery({ ...q.pipelines(r.name), refetchInterval: 4000 }), { data: d } = useQuery({ ...q.runs(r.name, page), refetchInterval: 2000 })
  if (!w) return error ? <Problem error={error} /> : <Loading />
  const make = at(r.name, '/edit', { new: 1, pipeline: 1 })
  return (
    <>
      {w.items.length ? (
        <div className="space-y-3">
          <div className="flex items-center justify-between"><H2>Pipelines</H2><Link className={button('outline')} to={make}><Plus className="h-3.5 w-3.5" aria-hidden />New pipeline</Link></div>
          <Card><ul>{w.items.map((i) => (
            <Row key={i.file} className="items-start">
              <Workflow className="mt-0.5 h-4 w-4 flex-shrink-0 text-ink-muted" aria-hidden />
              <div className="min-w-0 flex-1 space-y-1"><Link className="quiet font-medium" to={at(r.name, PHONE ? '/file' : '/edit', { path: `.nook/workflows/${i.file}`, ref: w.branch })}>{i.name}</Link>
                {i.error ? <p className="text-[14px] text-bad">{i.error}</p> : <Sub><span>{describe(i.on)}</span><span>{i.jobs.join(' → ')}</span></Sub>}
                {i.mac && !r.allow_mac && <Notice>This pipeline runs commands directly on your Mac, and that's off for this repo. <Link className="underline" to={at(r.name, '/settings')}>Change it in Settings</Link></Notice>}</div>
              {!i.error && <Act look="primary" icon={Play} aria-label={`Run ${i.name}`} act={async () => go(`/run/${(await api<{ id: number }>('POST', `/repos/${enc(r.name)}/run`, { file: i.file, branch: w.branch })).id}`)}>Run</Act>}
            </Row>
          ))}</ul></Card>
        </div>
      ) : PHONE ? <Empty title="No pipelines yet" icon={Workflow}><p>You can set one up on your Mac.</p></Empty> : <Empty title="Test and deploy on every push" icon={Workflow}><p>A pipeline is a small file in your repo that says what to run. Start from one that fits your project.</p>{r.empty ? <p className="text-[14px]">Push some code first, so Nook can suggest one.</p> : <Link className={button('primary')} to={make}>Set up a pipeline</Link>}</Empty>}
      {d && d.runs.length > 0 && <div className="space-y-3"><H2>Runs</H2><Card><ul>{d.runs.map((x) => <RunRow key={x.id} r={x} repo={false} />)}</ul></Card><Pager d={d} /></div>}
    </>
  )
}

export function RunsPage() {
  useTitle('Runs')
  const page = useSearchParams()[0].get('page') ?? '', { data: d, error } = useQuery({ ...q.runs('', page), refetchInterval: 2500, placeholderData: (old) => old })
  return (
    <Page><Head title="Runs" />
      {!d ? error ? <Problem error={error} /> : <Loading /> : d.runs.length ? <><Card><ul>{d.runs.map((r) => <RunRow key={r.id} r={r} />)}</ul></Card><Pager d={d} /></>
        : <Empty title="Nothing has run yet" icon={Activity}><p>Runs appear here when a repo has a pipeline.</p><Link className={button('outline')} to="/">Go to your repos</Link></Empty>}
    </Page>
  )
}

export function RunPage() { const id = useParams().id!; return <OneRun key={id} id={id} /> }
const current = (run: RunFull, picked: number | null): Job | undefined => run.jobs.find((j) => j.id === picked) ?? run.jobs.find((j) => j.status === 'running') ?? run.jobs.find((j) => j.status === 'failed')
  ?? run.jobs.filter((j) => over(j.status) && j.status !== 'skipped').pop() ?? run.jobs[0]

function OneRun({ id }: { id: string }) {
  const go = useNavigate(), client = useQueryClient(), [picked, pick] = useState<number | null>(null), watched = useRef<number | null>(null)
  const { data: run, error } = useQuery({ ...q.run(id), refetchInterval: (x) => (x.state.data && over(x.state.data.status) ? 5000 : 800) })
  useTitle(run ? `${run.message} · ${run.repo}` : 'Run')
  const { data: r } = useQuery({ ...q.repo(run?.repo ?? ''), enabled: !!run })
  const side = !!run && !!r && run.branch !== r.default_branch && r.branches.some((b) => b.name === run.branch)
  const status = run?.status
  useEffect(() => { if (status) client.invalidateQueries({ queryKey: ['overview'] }) }, [status, client]) // the sidebar's dot changes with it
  if (!run) return <Page>{error ? <Problem error={error} /> : <Loading />}</Page>
  const job = current(run, picked), now = job?.steps.find((s) => s.status === 'running')
  if (now) watched.current = now.id // stays open when it ends, so its output isn't closed while being read
  return (
    <Page>
      <div className="space-y-2">
        <Sub><Link className="quiet" to={at(run.repo)}>{run.repo}</Link><span><Link className="quiet" to={at(run.repo, '/pipelines')}>{run.name}</Link> #{run.number}</span></Sub>
        <Head title={run.message}>
          {over(run.status) ? <Act icon={RotateCcw} act={async () => go(`/run/${(await api<{ id: number }>('POST', `/runs/${id}/rerun`)).id}`)}>Run again</Act>
            : <Act icon={Square} act={async () => { await api('POST', `/runs/${id}/cancel`); toast('Stopping…'); client.invalidateQueries({ queryKey: ['run', id] }) }}>Cancel</Act>}
        </Head>
        <div className="flex flex-wrap items-center gap-3"><RunBadge s={run.status} /><Sub><span>{EVENT[run.event]}</span><span><GitBranch className="mr-1 inline h-3 w-3" aria-hidden />{run.branch}</span><Sha repo={run.repo} sha={run.sha} />{side && <Link className="link" to={at(run.repo, '/review', { branch: run.branch })}>Review and merge</Link>}<When t={run.created} />{run.started && <Took from={run.started} to={run.finished} />}</Sub></div>
      </div>
      {run.error && <Notice tone="bad">{run.error}</Notice>}
      <Results jobs={run.jobs} pick={pick} />
      {run.jobs.length > 1 && <Graph jobs={run.jobs} picked={job?.id} pick={pick} />}
      {job && <Card>
        <div className="flex flex-wrap items-center justify-between gap-3 border-b px-4 py-3"><H2 className="flex items-center gap-2"><Mark s={job.status} />{job.name}</H2><div className="flex items-center gap-3 text-[14px] text-ink-muted">{job.where}{job.port && job.status === 'success' && <Out href={`http://localhost:${job.port}`}>Open app</Out>}</div></div>
        <ul>{job.steps.map((s) => <StepRow key={s.id} s={s} last={!now && s.id === watched.current} />)}</ul>
      </Card>}
    </Page>
  )
}
/** The totals of each job's tests, and the names of those that failed. */
function Results({ jobs, pick }: { jobs: Job[]; pick: (id: number) => void }) {
  const list = jobs.filter((j): j is Job & { tests: Tests } => !!j.tests)
  if (!list.length) return null
  return (
    <Card aria-label="Test results"><ul>{list.map((j) => {
      const { passed, failed, skipped, names } = j.tests, rest = Math.max(0, failed - Math.min(names.length, SHOWN))
      return (
        <li key={j.id} className="space-y-2 px-4 py-3 [&:not(:first-child)]:border-t">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <Mark s={failed ? 'failed' : 'success'} label={failed ? 'Some tests failed' : 'All tests passed'} />
            <p className="text-base font-semibold tabular-nums">{failed > 0 && <span className="text-bad">{failed.toLocaleString()} failed</span>}{failed > 0 && passed > 0 && ', '}{(passed > 0 || !failed) && <span>{passed.toLocaleString()} passed</span>}{!failed && ', 0 failed'}{skipped > 0 && <span className="font-normal text-ink-muted">, {skipped.toLocaleString()} skipped</span>}</p>
            {jobs.length > 1 && <button type="button" onClick={() => pick(j.id)} className="link rounded text-[14px]">{j.name}</button>}
            {!failed && j.broke && <span className="text-[14px] font-medium text-bad">“{j.broke}” failed for another reason</span>}
          </div>
          {failed > 0 && names.length > 0 && <ul aria-label="Failed tests" className="space-y-1 pl-7">{names.slice(0, SHOWN).map((n) => <li key={n}><Mono className="text-ink-secondary [overflow-wrap:anywhere]">{n}</Mono></li>)}{rest > 0 && <li className="text-[14px] text-ink-muted">and {rest.toLocaleString()} more in the log below</li>}</ul>}
        </li>
      )
    })}</ul></Card>
  )
}
const SHOWN = 10
function StepRow({ s, last }: { s: Step; last: boolean }) {
  const [chosen, choose] = useState<boolean | null>(null), on = chosen ?? (last || s.status === 'running' || s.status === 'failed')
  return (
    <li className="[&:not(:first-child)]:border-t">
      <button type="button" aria-expanded={on} onClick={() => choose(!on)} className="flex w-full items-center gap-3 px-4 py-2.5 text-left transition-colors hover:bg-surface-subtle focus-visible:ring-inset">
        <ChevronRight className={cn('h-4 w-4 flex-shrink-0 text-ink-muted transition-transform duration-100', on && 'rotate-90')} aria-hidden /><Mark s={s.status} /><span className="min-w-0 flex-1 truncate font-medium">{s.name}</span><span className="text-[14px] text-ink-muted">{s.started && <Took from={s.started} to={s.finished} />}</span>
      </button>
      {on && <div className="relative"><StepLog id={s.id} name={s.name} />{over(s.status) && s.started && <a href={`/api/steps/${s.id}/log.txt`} target="_blank" rel="noopener" className="absolute right-3 top-2 rounded bg-slate-800/90 px-2 py-0.5 text-xs text-slate-300 hover:text-white">Full log</a>}</div>}
    </li>
  )
}

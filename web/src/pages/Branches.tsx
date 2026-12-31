// Branches: what is waiting to go into the main one, and the page to look it over and merge it.
import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Check, FlaskConical, GitBranch, GitCommitHorizontal, GitMerge, Trash2, TriangleAlert } from 'lucide-react'
import { api, type BranchInfo, enc, q, qs, type Repo, type Review } from '../lib/api'
import { at } from '../lib/links'
import { PHONE } from '../lib/phone'
import { cn, plural } from '../lib/format'
import { useTitle } from '../components/Layout'
import { Mark, RunRow, Sha } from '../components/status'
import { Act, ask, button, Card, CopyLine, Empty, H2, Loading, Mono, Notice, Problem, Row, Sub, toast, When } from '../components/ui'
import { Changes } from './Commits'
import { useRepo } from './Repo'

const review = (repo: string, branch: string) => at(repo, '/review', { branch })
/** Branch names may hold characters the shell would act on. */
const sh = (s: string) => (/^[\w./@-]+$/.test(s) ? s : `'${s.replaceAll("'", "'\\''")}'`)
const list = (names: string[]) => new Intl.ListFormat('en').format([...new Set(names)])

function Remove({ r, name, merged, then }: { r: Repo; name: string; merged: boolean; then?: () => void }) {
  const client = useQueryClient()
  return (
    <Act small={!then} look={then ? 'outline' : 'ghost'} icon={Trash2} aria-label={`Delete ${name}`} act={async () => {
      if (!(await ask({ title: `Delete the branch ${name}?`, text: merged ? `All its commits are in ${r.default_branch}, so nothing is lost.` : 'Commits that are only on this branch will be lost.', yes: 'Delete branch', danger: !merged }))) return
      await api('DELETE', `/repos/${enc(r.name)}/branch${qs({ name })}`)
      toast('Branch deleted'); then?.()
      await Promise.all([client.invalidateQueries({ queryKey: ['repo', r.name] }), client.invalidateQueries({ queryKey: ['branches', r.name] })])
    }}>{then ? 'Delete branch' : 'Delete'}</Act>
  )
}

export function BranchesPage() {
  const r = useRepo(), { data: d, error } = useQuery({ ...q.branches(r.name), enabled: !r.empty, refetchInterval: 4000 })
  useTitle(`Branches · ${r.name}`)
  if (r.empty) return <Empty title="No branches yet" icon={GitBranch}><Link className="link" to={at(r.name)}>See how to push your code</Link></Empty>
  if (!d) return error ? <Problem error={error} /> : <Loading />
  const open = d.items.filter((b) => b.ahead), done = d.items.filter((b) => !b.ahead)
  const row = (b: BranchInfo) => (
    <Row key={b.name}>
      {b.tests ? <Mark s={b.tests} label={{ success: 'Tests passed', failed: 'Tests failed', running: 'Tests running' }[b.tests]} /> : <GitBranch className="h-4 w-4 flex-shrink-0 text-ink-muted" aria-hidden />}
      <div className="min-w-0 flex-1"><Link className="quiet block truncate font-medium" to={b.ahead ? review(r.name, b.name) : at(r.name, '', { ref: b.name })}>{b.name}</Link>
        <Sub>{b.ahead > 0 && <span>{plural(b.ahead, 'new commit')}</span>}{b.behind > 0 && b.ahead > 0 && <span>{b.behind} behind {d.into}</span>}<span className="max-w-full truncate">{b.subject}</span><When t={b.time} /></Sub></div>
      <Remove r={r} name={b.name} merged={!b.ahead} />
      {b.ahead > 0 && <Link className={cn(button('outline', true), 'hidden sm:inline-flex')} aria-label={`Review ${b.name}`} to={review(r.name, b.name)}>Review</Link>}
    </Row>
  )
  return (
    <>
      {open.length ? <section className="space-y-2"><H2>Not in {d.into} yet</H2><Card><ul>{open.map(row)}</ul></Card></section>
        : <Empty title={`Everything is in ${d.into}`} icon={Check}>
          <p>To try something without touching {d.into}, push it to another branch. It's tested there, and you can look it over and merge it here.</p>
          <div className="w-full text-left"><CopyLine text="git switch -c my-change" /></div><div className="w-full text-left"><CopyLine text="git push -u origin my-change" /></div>
        </Empty>}
      {done.length > 0 && <section className="space-y-2"><H2>Already in {d.into}</H2><p className="text-[14px] text-ink-muted">These have nothing new, so they can be deleted.</p><Card><ul>{done.map(row)}</ul></Card></section>}
    </>
  )
}

export function ReviewPage() {
  const r = useRepo(), branch = useSearchParams()[0].get('branch') ?? ''
  useTitle(`${branch} · ${r.name}`)
  const { data: d, error } = useQuery({ ...q.review(r.name, branch), refetchInterval: 2500 })
  if (!d || d.branch !== branch) return error ? <Problem error={error} /> : <Loading rows={10} />
  return (
    <>
      <div className="space-y-1.5">
        <h2 className="flex flex-wrap items-center gap-2 text-lg font-semibold tracking-tight [overflow-wrap:anywhere]">{branch}<ArrowRight className="h-4 w-4 text-ink-muted" aria-label="into" />{d.into}</h2>
        <Sub>{d.ahead > 0 && <span>{plural(d.ahead, 'new commit')}</span>}{d.behind > 0 && <span>{d.behind} behind {d.into}</span>}<Link className="quiet" to={at(r.name, '', { ref: branch })}>Browse its code</Link></Sub>
      </div>
      <Merge key={branch} r={r} d={d} />
      {d.runs.length > 0 && <section className="space-y-2"><H2>Tests</H2><Card><ul>{d.runs.map((x) => <RunRow key={x.id} r={x} repo={false} />)}</ul></Card></section>}
      {d.commits.length > 0 && <section className="space-y-2"><H2>Commits</H2>
        <Card><ul>{d.commits.map((c) => <Row key={c.sha} className="py-2.5">{c.run ? <Link to={`/run/${c.run.id}`} className="rounded-full"><Mark s={c.run.status} /></Link> : <GitCommitHorizontal className="h-4 w-4 text-border-strong" aria-hidden />}<div className="min-w-0 flex-1"><Link className="quiet block truncate font-medium" to={at(r.name, `/commit/${c.sha}`)}>{c.subject}</Link><Sub><span>{c.author}</span><When t={c.time} /></Sub></div><Sha repo={r.name} sha={c.sha} /></Row>)}</ul></Card>
        {d.ahead > d.commits.length && <p className="text-[14px] text-ink-muted">Only the newest {d.commits.length} are listed. <Link className="link" to={at(r.name, '/commits', { ref: branch })}>See the full history</Link></p>}</section>}
      {d.ahead > 0 && d.base && <What repo={r.name} from={d.base} to={d.sha} />}
    </>
  )
}
function What({ repo, from, to }: { repo: string; from: string; to: string }) {
  const { data, error } = useQuery(q.changes(repo, from, to))
  if (!data) return error ? <Notice tone="bad">{String((error as Error).message)}</Notice> : <Loading />
  return <section className="space-y-3"><Changes files={data.files} id={to} /></section>
}

function Merge({ r, d }: { r: Repo; d: Review }) {
  const go = useNavigate(), client = useQueryClient(), [tidy, setTidy] = useState(false)
  if (d.state === 'merged') return (
    <Panel tone="ok" icon={Check} title={`${d.into} already has everything in this branch`}><Remove r={r} name={d.branch} merged then={() => go(at(r.name, '/branches'), { replace: true })} /></Panel>
  )
  if (d.state === 'unrelated') return <Panel tone="bad" icon={TriangleAlert} title="This branch can't be merged"><p>It has no history in common with {d.into}.</p></Panel>
  if (d.state === 'conflicts') return <Conflicts r={r} d={d} />
  const [title, tone] = d.tests === 'success' ? ['Tests passed. Ready to merge.', 'ok'] as const
    : d.tests === 'failed' ? ["The tests didn't pass on this branch", 'bad'] as const
    : d.tests === 'running' ? ['The tests are still running', 'run'] as const
    : [d.expected || d.together ? "This branch hasn't been tested" : 'Ready to merge. No pipeline tests this branch.', 'idle'] as const
  if (PHONE) return <Panel tone={tone} icon={tone === 'bad' ? TriangleAlert : GitMerge} title={title}>You can merge it on your Mac.</Panel>
  const after = d.starts.length ? `Merging runs ${list(d.starts)} on ${d.into}${d.deploys.length ? `, which updates ${list(d.deploys)} if everything passes` : ''}.` : ''
  const merge = async () => {
    if (d.tests !== 'success' && (d.tests || d.expected || d.together)) {
      const why = d.tests === 'failed' ? "Its tests didn't pass" : d.tests === 'running' ? 'Its tests are still running' : "It hasn't been tested"
      if (!(await ask({ title: `Merge ${d.branch} anyway?`, text: `${why}, so this could break ${d.into}.`, yes: 'Merge anyway', danger: true }))) return
    }
    const done = await api<{ runs: number[] }>('POST', `/repos/${enc(r.name)}/merge`, { branch: d.branch, sha: d.sha, into: d.into, into_sha: d.into_sha, delete: tidy })
    toast(`Merged into ${d.into}`)
    go(done.runs.length ? `/run/${done.runs[0]}` : at(r.name, '/branches'))
    for (const queryKey of [['repo', r.name], ['branches', r.name], ['review', r.name], ['overview'], ['folders']]) client.invalidateQueries({ queryKey })
  }
  // The other way round: bring the main branch's news into this one, which tests the two together.
  const together = async () => {
    await api('POST', `/repos/${enc(r.name)}/merge`, { branch: d.into, sha: d.into_sha, into: d.branch, into_sha: d.sha })
    toast(`Testing with the latest ${d.into}`)
    await Promise.all([client.invalidateQueries({ queryKey: ['review', r.name] }), client.invalidateQueries({ queryKey: ['repo', r.name] })])
  }
  return (
    <Panel tone={tone} icon={tone === 'bad' ? TriangleAlert : GitMerge} title={title}>
      {(after || d.behind > 0) && <div className="space-y-1">{after && <p>{after}</p>}{d.behind > 0 && <p>{d.into} has {plural(d.behind, 'commit')} this branch doesn't. They fit together without conflicts, but haven't been tested together.{d.together && <> <b className="font-medium text-ink">Test together</b> adds them to this branch and runs its tests.</>}</p>}</div>}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <Act look={d.tests === 'failed' ? 'danger' : 'primary'} icon={GitMerge} act={merge}>Merge into {d.into}</Act>
        {d.together && <Act icon={FlaskConical} act={together}>Test together</Act>}
        <label className="flex cursor-pointer items-center gap-2 text-[14px] text-ink-secondary"><input type="checkbox" className="h-4 w-4 accent-brand-600" checked={tidy} onChange={(e) => setTidy(e.target.checked)} />Delete this branch afterwards</label>
      </div>
    </Panel>
  )
}
const EDGE = { ok: 'border-ok/40', bad: 'border-bad/40', run: 'border-run/40', idle: '', warn: 'border-warn/40' }
const INK = { ok: 'text-ok', bad: 'text-bad', run: 'text-run', idle: 'text-ink-muted', warn: 'text-warn' }
function Panel({ tone, icon: Icon, title, children }: { tone: keyof typeof EDGE; icon: typeof Check; title: string; children: React.ReactNode }) {
  return <Card aria-label="Merge" className={cn('space-y-3 p-5', EDGE[tone])}><h3 className="flex items-center gap-2 font-semibold"><Icon className={cn('h-4 w-4 flex-shrink-0', INK[tone])} aria-hidden />{title}</h3><div className="space-y-3 text-ink-secondary">{children}</div></Card>
}
function Conflicts({ r, d }: { r: Repo; d: Review }) {
  const { data } = useQuery({ ...q.folders(r.name), enabled: !PHONE }), here = data?.folders[0], remote = sh(here?.remote ?? 'origin')
  return (
    <Panel tone="warn" icon={TriangleAlert} title={`This branch and ${d.into} changed the same lines`}>
      <p>{PHONE ? 'You can sort this out on your Mac:' : `Choose what to keep in ${plural(d.conflicts.length, 'file')}, then push. This page updates by itself.`}</p>
      <ul className="space-y-1">{d.conflicts.map((f) => <li key={f}><Mono className="[overflow-wrap:anywhere]">{f}</Mono></li>)}</ul>
      {!PHONE && <><p>{here ? <>In <Mono>{here.shown}</Mono>:</> : 'In your copy of the repo:'}</p>
      <div className="space-y-2"><CopyLine text={`git fetch ${remote} && git switch ${sh(d.branch)} && git merge ${remote}/${sh(d.into)}`} /></div>
      <p>Edit those files, then:</p>
      <div className="space-y-2"><CopyLine text={`git commit -a --no-edit && git push ${remote} ${sh(d.branch)}`} /></div></>}
    </Panel>
  )
}

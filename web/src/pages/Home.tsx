import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Download, FolderPlus, Plus, Sparkles } from 'lucide-react'
import { q } from '../lib/api'
import { at } from '../lib/links'
import { cn } from '../lib/format'
import { PHONE } from '../lib/phone'
import { Attention } from '../components/Attention'
import { useTitle } from '../components/Layout'
import { Health, RunRow } from '../components/status'
import { button, Card, H2, Head, Loading, Page, Problem, When } from '../components/ui'

const STARTS = [
  ['/new?start=example', Sparkles, 'Try the example', 'A small website that tests and publishes itself. Takes under a minute.'],
  ['/new?start=import', Download, 'Import a repo', 'Copy one from GitHub, or from a folder on this Mac.'],
  ['/new', FolderPlus, 'Start empty', 'Make a new repo and push your code to it.'],
] as const

export default function Home() {
  useTitle('')
  const { data, error } = useQuery(q.overview())
  if (!data) return <Page>{error ? <Problem error={error} /> : <Loading />}</Page>
  if (!data.repos.length) return (
    <Page className="max-w-4xl py-16">
      <div className="space-y-3 text-center"><h1 className="text-3xl font-bold tracking-tight">Your code, tested and running on this Mac.</h1><p className="mx-auto max-w-xl text-base text-ink-muted">Push to a repo here and Nook runs your tests, then puts the new version live. Your repos stay on this computer.</p></div>
      <div className="grid gap-4 pt-4 sm:grid-cols-3">{STARTS.map(([to, Icon, t, s]) => <Link key={to} to={to} className="rounded-xl border bg-surface p-5 shadow-card transition hover:border-brand-400 hover:shadow-card-hover"><span className="mb-3 grid h-9 w-9 place-items-center rounded-lg bg-run-soft text-run"><Icon className="h-4 w-4" aria-hidden /></span><span className="block font-semibold">{t}</span><span className="mt-1 block text-[14px] text-ink-muted">{s}</span></Link>)}</div>
    </Page>
  )
  return (
    <Page>
      <Head title="Repos"><Link to="/new" className={button('primary')}><Plus className="h-3.5 w-3.5" aria-hidden />New repo</Link></Head>
      <Attention />
      <ul className={cn('grid grid-cols-1 gap-4', data.repos.length > 1 && 'lg:grid-cols-2')}>
        {data.repos.map((r) => (
          <li key={r.id} className="relative flex flex-col gap-3 rounded-xl border bg-surface p-5 shadow-card transition hover:border-border-strong hover:shadow-card-hover">
            <div className="flex items-baseline justify-between gap-3"><h2 className="truncate text-base font-semibold"><Link to={at(r.name)} className="after:absolute after:inset-0 after:rounded-xl">{r.name}</Link></h2><span className="text-[14px] text-ink-muted">{r.commit && <When t={r.commit.time} />}</span></div>
            <p className={cn('truncate text-ink-muted', r.status === 'failed' && 'text-bad')}>{r.status === 'importing' ? 'Importing…' : r.status === 'failed' ? "The import didn't work" : r.commit ? r.commit.subject : 'Empty. Open it to see how to push your code.'}</p>
            <div className="mt-auto [&_a]:relative [&_a]:z-10">{r.runs.length || r.apps.length ? <Health runs={r.runs} apps={r.apps} /> : r.commit && <p className="text-[14px] text-ink-muted">{r.pipelines ? <>Nothing has run on the main branch yet. <Link className="link underline" to={at(r.name, '/pipelines')}>See pipelines</Link></> : PHONE ? 'No pipeline yet.' : <><Link className="link underline" to={at(r.name, '/pipelines')}>Set up a pipeline</Link> to test and deploy this repo.</>}</p>}</div>
          </li>
        ))}
      </ul>
      {data.runs.length > 0 && <div className="space-y-3"><div className="flex items-center justify-between"><H2>Recent runs</H2><Link to="/runs" className="link text-[14px]">See all</Link></div><Card><ul>{data.runs.slice(0, 6).map((r) => <RunRow key={r.id} r={r} />)}</ul></Card></div>}
    </Page>
  )
}

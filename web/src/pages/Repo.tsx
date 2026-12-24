// The frame around every page of one repo: its name, its tabs, and what to show before it has code.
import { useEffect } from 'react'
import { Link, Outlet, useLocation, useNavigate, useOutletContext, useParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Copy } from 'lucide-react'
import { ahead, api, enc, q, type Repo } from '../lib/api'
import { at } from '../lib/links'
import { cn } from '../lib/format'
import { Act, Button, Card, CopyLine, Loading, Notice, open, Page, Problem, Sheet } from '../components/ui'

export const useRepo = () => useOutletContext<Repo>()

export default function RepoLayout() {
  const name = useParams().repo!, client = useQueryClient(), go = useNavigate(), page = useLocation()
  const { data: r, error } = useQuery({ ...q.repo(name), refetchInterval: 2500 })
  const ready = r?.status === 'ready' && !r.empty
  // The other tabs are a click away, so have them ready.
  useEffect(() => { if (ready) for (const p of ['', '/commits', '/pipelines', '/apps', '/settings']) ahead(client, at(name, p)).catch(() => {}) }, [ready, name, client])
  if (!r) return <Page>{error ? <Problem error={error} /> : <Loading />}</Page>
  if (r.status === 'importing') return <Page className="max-w-2xl"><Card className="space-y-4 p-8 text-center"><h1 className="text-lg font-semibold">Importing {r.name}</h1><p className="text-ink-muted">Copying the full history. Large repos can take a few minutes, and you can leave this page.</p><div className="h-1.5 overflow-hidden rounded-full bg-surface-muted"><div className="h-full w-1/3 animate-slide rounded-full bg-brand-500" /></div></Card></Page>
  if (r.status === 'failed') return (
    <Page className="max-w-2xl"><Card className="space-y-4 p-8"><h1 className="text-lg font-semibold">The import didn't work</h1><pre className="term rounded-lg px-4 py-3">{r.error}</pre><p className="text-ink-muted">Check the address. For a private repo, make sure <code className="font-mono">git clone</code> works with it in Terminal.</p>
      <Act act={async () => { await api('DELETE', `/repos/${enc(name)}`); client.removeQueries({ queryKey: ['repo', name] }); client.invalidateQueries({ queryKey: ['overview'] }); go('/new?start=import') }}>Remove it and try again</Act></Card></Page>
  )
  const part = page.pathname.split('/')[3] ?? '', flow = part === 'edit' && (page.search.includes('pipeline=1') || page.search.includes('workflows%2F'))
  const tab = flow ? 'pipelines' : ['', 'file', 'edit'].includes(part) ? '' : part === 'commit' ? 'commits' : part
  return (
    <>
      <div className="border-b bg-surface">
        <div className="mx-auto max-w-6xl px-4 pt-5 sm:px-6 lg:px-8">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0"><h1 className="text-xl font-semibold tracking-tight [overflow-wrap:anywhere]">{r.name}</h1>{r.description && <p className="mt-0.5 text-ink-muted">{r.description}</p>}</div>
            {!r.empty && <Button icon={Copy} onClick={() => open((close) => <Sheet title={`Clone ${r.name}`} foot={<Button onClick={() => close()}>Close</Button>}><p>Run this in Terminal. No password is needed on this Mac.</p><CopyLine text={`git clone ${r.clone_url}`} /><p>Or connect a project you already have:</p><CopyLine text={`git remote add nook ${r.clone_url}`} /></Sheet>, 'max-w-lg')}>Clone</Button>}
          </div>
          <nav aria-label={r.name} className="-mb-px mt-3 flex gap-1 overflow-x-auto">
            {([['', 'Code'], ['commits', 'Commits'], ['pipelines', 'Pipelines'], ['apps', 'Apps'], ['settings', 'Settings']] as const).map(([k, t]) => (
              <Link key={k} to={at(name, k && '/' + k)} aria-current={k === tab ? 'page' : undefined} className={cn('border-b-2 px-3 py-2 text-[13px] font-medium transition-colors duration-100 focus-visible:ring-inset', k === tab ? 'border-brand-500 text-ink' : 'border-transparent text-ink-muted hover:border-border-strong hover:text-ink')}>{t}</Link>
            ))}
          </nav>
        </div>
      </div>
      <Page>
        {r.backup?.status === 'failed' && tab !== 'settings' && <Notice tone="bad">The GitHub backup didn't work, so your latest code may exist only on this Mac. <Link className="underline" to={at(name, '/settings') + '#backup'}>See why</Link></Notice>}
        <Outlet context={r} />
      </Page>
    </>
  )
}

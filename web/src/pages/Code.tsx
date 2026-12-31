import { useMemo } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { File, Folder, GitBranch, GitMerge, Link2, Pencil, Plus, Trash2, UploadCloud } from 'lucide-react'
import { api, enc, q, qs, type Repo, shaOf } from '../lib/api'
import { at, fixLinks } from '../lib/links'
import { PHONE } from '../lib/phone'
import { cn, plural, size } from '../lib/format'
import { useTitle } from '../components/Layout'
import { Track } from '../components/status'
import { Act, ask, button, Card, CopyLine, Empty, Loading, Problem, Sub, toast, When } from '../components/ui'
import { useRepo } from './Repo'

export function RefPicker({ r, page, path }: { r: Repo; page: string; path?: string }) {
  const [query] = useSearchParams(), go = useNavigate(), ref = query.get('ref') || r.default_branch
  const known = [...r.branches, ...r.tags].some((b) => b.name === ref)
  return (
    <label className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border-strong/80 bg-surface pl-2.5 text-[14px] font-medium focus-within:ring-2 focus-within:ring-brand-400">
      <GitBranch className="h-3.5 w-3.5 text-ink-muted" aria-hidden /><span className="sr-only">Branch or tag</span>
      <select value={ref} onChange={(e) => go(at(r.name, page, { ref: e.target.value === r.default_branch ? null : e.target.value, path }))} className="h-full max-w-56 cursor-pointer rounded-lg bg-transparent pr-2 outline-none focus-visible:ring-0">
        {!known && <option value={ref}>{ref.slice(0, 12)}</option>}
        <optgroup label="Branches">{r.branches.map((b) => <option key={b.name}>{b.name}</option>)}</optgroup>
        {r.tags.length > 0 && <optgroup label="Tags">{r.tags.map((b) => <option key={b.name}>{b.name}</option>)}</optgroup>}
      </select>
    </label>
  )
}
export function Path({ repo, refName, path }: { repo: string; refName: string | null; path: string }) {
  const parts = path.split('/')
  return <nav aria-label="Path" className="flex flex-wrap items-center gap-1 text-[14px]"><Link className="link font-medium" to={at(repo, '', { ref: refName })}>{repo}</Link>{parts.map((x, i) => <span key={i} className="flex items-center gap-1"><span className="text-ink-muted">/</span>{i === parts.length - 1 ? <b className="font-semibold">{x}</b> : <Link className="link" to={at(repo, '', { ref: refName, path: parts.slice(0, i + 1).join('/') })}>{x}</Link>}</span>)}</nav>
}
const Bar = ({ children }: { children: React.ReactNode }) => <div className="flex flex-wrap items-center justify-between gap-3 border-b bg-surface-subtle px-4 py-2.5">{children}</div>
function Markdown({ html, repo, refName, folder }: { html: string; repo: string; refName: string | null; folder: string }) {
  const ready = useMemo(() => ({ __html: fixLinks(html, repo, refName, folder) }), [html, repo, refName, folder])
  return <div className="md" dangerouslySetInnerHTML={ready} />
}

function Push({ r }: { r: Repo }) {
  if (PHONE) return <Empty title="No code yet" icon={UploadCloud}><p>It appears here when you push some.</p></Empty>
  return (
    <Card className="mx-auto max-w-2xl space-y-4 p-8">
      <h2 className="flex items-center gap-2 text-base font-semibold"><UploadCloud className="h-5 w-5 text-run" aria-hidden />Push your code here</h2>
      <p className="text-ink-secondary">From a project that already uses git:</p><CopyLine text={`git remote add nook ${r.clone_url}`} /><CopyLine text="git push nook HEAD" />
      <p className="text-ink-secondary">From a folder that doesn't use git yet, run this first:</p><CopyLine text={'git init -b main && git add -A && git commit -m "First commit"'} />
      <p className="text-[14px] text-ink-muted">This page updates by itself when your code arrives. You can also <Link className="link" to={at(r.name, '/edit', { new: 1 })}>write a file here</Link>.</p>
    </Card>
  )
}

export function TreePage() {
  const r = useRepo(), [query] = useSearchParams(), path = query.get('path') ?? '', refName = query.get('ref')
  useTitle(path ? `${path} · ${r.name}` : r.name)
  const { data: t, error } = useQuery({ ...q.tree(r.name, shaOf(r, refName), path), enabled: !r.empty })
  if (r.empty) return <Push r={r} />
  const folder = path ? path + '/' : '', ref = refName || r.default_branch
  return (
    <>
      {!path && (r.runs.length > 0 || r.apps.length > 0) && <Card className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"><Track runs={r.runs} apps={r.apps} />{r.runs.length === 1 && <Link className="link text-[14px] font-medium" to={`/run/${r.runs[0].id}`}>See run</Link>}</Card>}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3"><RefPicker r={r} page="" path={path} />{path && <Path repo={r.name} refName={refName} path={path} />}</div>
        {r.branches.some((b) => b.name === ref) && <div className="flex gap-2">{ref !== r.default_branch && <Link className={button('outline')} to={at(r.name, '/review', { branch: ref })}><GitMerge className="h-3.5 w-3.5" aria-hidden />Review and merge</Link>}<Link className={button('outline')} to={at(r.name, '/edit', { ref, path: folder, new: 1 })}><Plus className="h-3.5 w-3.5" aria-hidden />Add file</Link></div>}
      </div>
      {!t ? error ? <Problem error={error} /> : <Loading rows={10} /> : <>
        <Card>
          <Bar><Link className="quiet min-w-0 truncate font-medium" to={at(r.name, `/commit/${t.commit.sha}`)}>{t.commit.subject}</Link><Sub><span>{t.commit.author}</span><When t={t.commit.time} /><Link className="quiet" to={at(r.name, '/commits', { ref: refName })}>{refName && refName !== r.default_branch ? 'History' : plural(r.commits, 'commit')}</Link></Sub></Bar>
          <table className="w-full table-fixed"><colgroup><col className="sm:w-[32%]" /><col className="hidden sm:table-column" /><col className="w-32" /></colgroup><thead><tr className="sr-only"><th>Name</th><th>Last change</th><th>When</th></tr></thead>
            <tbody>{t.items.map((i) => {
              const Icon = i.type === 'tree' ? Folder : i.type === 'commit' ? Link2 : File
              return (
                <tr key={i.name} className="transition-colors hover:bg-surface-subtle [&:not(:first-child)]:border-t">
                  <td className="px-4 py-2"><span className="flex items-center gap-2.5"><Icon className={cn('h-4 w-4 flex-shrink-0 text-ink-muted', i.type === 'tree' && 'fill-brand-400/25 text-brand-400')} aria-hidden />{i.type === 'commit' ? i.name : <Link className="quiet truncate" to={at(r.name, i.type === 'tree' ? '' : '/file', { ref: refName, path: folder + i.name })}>{i.name}</Link>}</span></td>
                  <td className="hidden px-4 py-2 text-[14px] text-ink-muted sm:table-cell">{i.change && <Link className="quiet block truncate" to={at(r.name, `/commit/${i.change.sha}`)}>{i.change.subject}</Link>}</td>
                  <td className="whitespace-nowrap py-2 pr-4 text-right text-[14px] text-ink-muted">{i.change && <When t={i.change.time} />}</td>
                </tr>
              )
            })}</tbody></table>
        </Card>
        {t.readme && <Card><Bar><span className="font-medium">{t.readme.name}</span></Bar>{t.readme.html != null ? <Markdown html={t.readme.html} repo={r.name} refName={refName} folder={path} /> : <pre className="md whitespace-pre-wrap font-mono !text-[14px]">{t.readme.text}</pre>}</Card>}
      </>}
    </>
  )
}

/** A whole file as one block, with the line numbers as another beside it: quick at any length. */
function Source({ lines }: { lines: string[] }) {
  const text = useMemo(() => ({ __html: lines.join('\n') + '\n' }), [lines]), numbers = useMemo(() => lines.map((_, i) => i + 1).join('\n'), [lines])
  return <div className="code flex py-2" tabIndex={0} role="region" aria-label="File contents"><pre aria-hidden className="sticky left-0 flex-shrink-0 select-none bg-surface pl-4 pr-4 text-right text-ink-muted">{numbers}</pre><pre className="min-w-0 pr-6" dangerouslySetInnerHTML={text} /></div>
}

export function FilePage() {
  const r = useRepo(), [query] = useSearchParams(), path = query.get('path') ?? '', refName = query.get('ref'), ref = refName || r.default_branch, sha = shaOf(r, refName)
  const go = useNavigate(), client = useQueryClient()
  useTitle(`${path} · ${r.name}`)
  const { data: f, error } = useQuery(q.file(r.name, sha, path))
  const raw = `/api/repos/${enc(r.name)}/raw${qs({ ref: sha, path })}`, onBranch = r.branches.some((b) => b.name === ref), source = !f?.html || query.get('view') === 'source'
  const remove = async () => {
    if (!f || !(await ask({ title: 'Delete this file?', text: `${path} will be removed from ${ref} in a new commit. You can still find it in the history.`, yes: 'Delete file', danger: true }))) return
    await api('POST', `/repos/${enc(r.name)}/files`, { path, content: null, branch: ref, expect: f.sha })
    await client.invalidateQueries({ queryKey: ['repo', r.name] })
    toast('File deleted'); go(at(r.name, '', { ref: refName }))
  }
  const picture = <div className="grid place-items-center bg-[repeating-conic-gradient(rgb(var(--surface-muted))_0_25%,transparent_0_50%)] bg-[length:20px_20px] p-8"><img src={raw} alt={path} className="max-h-[70vh] max-w-full" /></div>
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3"><RefPicker r={r} page="/file" path={path} /><Path repo={r.name} refName={refName} path={path} /></div>
        {f && <div className="flex flex-wrap gap-2">
          {f.html && <Link className={button('outline')} replace to={at(r.name, '/file', { ref: refName, path, view: source ? '' : 'source' })}>{source ? 'Show formatted' : 'Show source'}</Link>}
          {onBranch && f.editable && <Link className={button('outline')} to={at(r.name, '/edit', { ref, path })}><Pencil className="h-3.5 w-3.5" aria-hidden />Edit</Link>}
          {onBranch && <Act icon={Trash2} act={remove}>Delete</Act>}
        </div>}
      </div>
      {!f ? error ? <Problem error={error} /> : <Loading rows={12} /> : (
        <Card>
          <Bar>{f.commit && <Link className="quiet min-w-0 truncate font-medium" to={at(r.name, `/commit/${f.commit.sha}`)}>{f.commit.subject}</Link>}<Sub>{f.commit && <When t={f.commit.time} />}<span>{size(f.size)}</span><Link className="quiet" to={at(r.name, '/commits', { ref: refName, path })}>History</Link><a className="quiet" href={raw} target="_blank" rel="noopener">Raw</a></Sub></Bar>
          {f.kind === 'image' ? picture
            : f.kind !== 'text' ? <div className="flex flex-col items-center gap-3 px-6 py-12 text-ink-muted"><p>{f.kind === 'large' ? 'This file is too big to show here.' : "This file isn't text, so it can't be shown."}</p>{!PHONE && <a className={button('outline')} href={raw} download={path.split('/').pop()}>Download</a>}</div>
            : f.html && !source ? <Markdown html={f.html} repo={r.name} refName={refName} folder={path.split('/').slice(0, -1).join('/')} />
            : <>{f.image && picture}<Source lines={f.lines!} /></>}
        </Card>
      )}
    </>
  )
}

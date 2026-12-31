// Where a repo's code is on this Mac, so nobody works in an old copy by mistake.
import { useState } from 'react'
import { type QueryClient, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Code2, Copy, FolderGit2, Folders as Copies, FolderSearch, Settings2, TriangleAlert } from 'lucide-react'
import { api, type LocalFolder, type LocalFolders, q, type Repo } from '../lib/api'
import { cn, plural } from '../lib/format'
import { PHONE } from '../lib/phone'
import { Act, Button, Choice, copy, CopyButton, CopyLine, field, FormSheet, H2, Mono, More, Notice, open, Row, Sheet, toast } from './ui'

const EDITOR: Record<string, string> = { 'Visual Studio Code': 'VS Code' }
const again = (c: QueryClient) => c.invalidateQueries({ queryKey: ['folders'] })
const show = (path: string, where: 'finder' | 'editor') => api('POST', '/folders/open', { path, in: where })

const FINE = 'Up to date with Nook'
/** What is different between a folder and Nook, in words. */
function news(f: LocalFolder): [string, boolean] {
  const out = [
    f.changed ? `${plural(f.changed, 'change')} not committed` : '',
    f.new_branch ? 'this branch isn’t in Nook yet' : '',
    f.ahead ? `${plural(f.ahead, 'commit')} not pushed` : '',
    f.behind ? `${plural(f.behind, 'commit')} behind Nook, pull first` : '',
  ].filter(Boolean)
  if (out.length) return [out.join(' · '), !!f.behind]
  if (f.changed == null) return ["Nook can't read this folder", true]
  if (!f.branch) return ['Not on a branch', true]
  return f.ahead === 0 && f.behind === 0 ? [FINE, false] : ['No changes to commit', false]
}

function Open({ path, d, finder = true }: { path: string; d: LocalFolders; finder?: boolean }) {
  const client = useQueryClient()
  return (
    <span className="flex flex-shrink-0 gap-1 empty:hidden">
      {d.editors.length > 0 && <Act small icon={Code2} act={async () => {
        if (!d.editor && !(await open<boolean>((close) => <PickEditor d={d} close={close} client={client} />))) return
        await show(path, 'editor')
      }}>{d.editor ? `Open in ${EDITOR[d.editor] ?? d.editor}` : 'Open in editor'}</Act>}
      {finder && <Act small look="ghost" icon={FolderSearch} act={() => show(path, 'finder')}>Show in Finder</Act>}
    </span>
  )
}
const Where = ({ f }: { f: { path: string; shown: string } }) => <span className="flex min-w-0 items-center"><Mono className="min-w-0 text-ink [overflow-wrap:anywhere]">{f.shown}</Mono><CopyButton text={f.path} label="Copy path" /></span>
const PushesElsewhere = ({ f }: { f: LocalFolder }) => f.direct ? null : <span className="font-medium text-warn">{f.to ? `git push goes to ${f.to} here. ` : ''}Use git push {f.remote}</span>

/** One line: the folder to work in, whether it's up to date, and a warning about other copies. The rest is in its menu. */
export const FolderLine = (p: { repo: string; className?: string }) => (PHONE ? null : <Line {...p} />)
function Line({ repo, className }: { repo: string; className?: string }) {
  const { data: d } = useQuery({ ...q.folders(repo), refetchInterval: 5000 })
  if (!d) return <div className={cn('h-7', className)} />
  const f = d.folders[0], [text, warn] = f ? news(f) : ['', false], more = d.folders.length - 1, fine = !!f && text === FINE
  const details = () => open((close) => <Folders repo={repo} close={() => close()} />, 'max-w-2xl')
  return (
    <div role="group" aria-label="Folder on this Mac" className={cn('flex min-h-7 flex-wrap items-center gap-x-3 gap-y-1 text-[14px] text-ink-muted', className)}>
      <span className="flex min-w-0 items-center gap-1.5"><FolderGit2 className="h-4 w-4 flex-shrink-0" aria-hidden />{f ? <><span className="sr-only">Work in</span><Mono className="min-w-0 text-ink [overflow-wrap:anywhere]">{f.shown}</Mono></> : <span>{d.others.length ? 'No folder here pushes to Nook yet' : 'No folder on this Mac yet'}</span>}</span>
      {f && <span title={fine ? FINE : undefined} className={cn(warn && 'font-medium text-warn')}>{f.branch && <Mono>{f.branch}</Mono>}{fine ? <><CheckCircle2 className="ml-1 inline h-3.5 w-3.5 align-[-2px] text-ok" aria-hidden /><span className="sr-only">: {text}</span></> : <>{f.branch && ' · '}{text}</>}</span>}
      {f && <PushesElsewhere f={f} />}
      {f && <Open path={f.path} d={d} finder={false} />}
      {d.others.length > 0 && <Button small look="ghost" className="text-warn hover:text-warn" icon={TriangleAlert} onClick={details}>{plural(d.others.length, 'old or separate copy', 'old or separate copies')}</Button>}
      <More label="More for this folder" items={[
        ...(f ? [{ label: 'Copy path', icon: Copy, act: () => copy(f.path) }, { label: 'Show in Finder', icon: FolderSearch, act: () => show(f.path, 'finder') }] : []),
        ...(more > 0 ? [{ label: `See ${plural(more, 'more folder')}`, icon: Copies, act: details }] : []),
        { label: 'Folder settings', icon: Settings2, act: () => settings(d) },
      ]} />
    </div>
  )
}

function Folders({ repo, close }: { repo: string; close: () => void }) {
  const { data: d } = useQuery({ ...q.folders(repo), refetchInterval: 5000 })
  if (!d) return null
  return (
    <Sheet title={`${repo} on this Mac`} foot={<><Button onClick={() => settings(d)}>Folder settings</Button><Button look="primary" onClick={close}>Close</Button></>}>
      {d.folders.length > 0 ? <div className="space-y-2"><H2>Work here</H2><ul className="overflow-hidden rounded-lg border">{d.folders.map((f) => <Row key={f.path} className="flex-wrap"><div className="min-w-0 flex-1 basis-96"><Where f={f} /><p className="text-[14px] text-ink-muted">{f.branch && <><Mono>{f.branch}</Mono> · </>}{news(f)[0]}</p><p className="text-[14px]"><PushesElsewhere f={f} /></p></div><Open path={f.path} d={d} /></Row>)}</ul></div>
        : d.place && <div className="space-y-2"><H2>Get a folder that pushes to Nook</H2><Clone repo={repo} place={d.place} /></div>}
      {d.others.length > 0 && <div className="space-y-2"><H2>Don't work here by mistake</H2><p className="text-[14px] text-ink-muted">These are copies of the same project, but they aren't connected to Nook. What you change there isn't tested or deployed by Nook.</p>
        <ul className="overflow-hidden rounded-lg border">{d.others.map((f) => <Row key={f.path} className="flex-wrap"><div className="min-w-0 flex-1 basis-80"><Mono className="text-ink [overflow-wrap:anywhere]">{f.shown}</Mono><p className="text-[14px] text-warn">{f.to ? `Pushes to ${f.to}` : "Doesn't push anywhere"}</p></div><Act small look="ghost" icon={FolderSearch} act={() => show(f.path, 'finder')}>Show in Finder</Act></Row>)}</ul></div>}
      {d.cut && <Notice>There was too much to look through, so some folders may be missing. Choose smaller ones in Folder settings.</Notice>}
      <p className="text-[14px] text-ink-muted">Nook only looks at these folders. It never changes them.</p>
    </Sheet>
  )
}

const Clone = ({ repo, place }: { repo: string; place?: string | null }) => <CopyLine text={`git clone ${location.origin}/${repo}.git${place ? ' ' + place : ''}`} />
export const showClone = (r: Repo) => open((close) => <CloneSheet r={r} close={() => close()} />, 'max-w-xl')
function CloneSheet({ r, close }: { r: Repo; close: () => void }) {
  const { data: d } = useQuery(q.folders(r.name)), has = d?.folders[0]
  return (
    <Sheet title={`Clone ${r.name}`} foot={<Button onClick={close}>Close</Button>}>
      {has && <Notice>You already work on this in <Mono>{has.shown}</Mono>. A second folder is easy to mix up with it.</Notice>}
      <p>Run this in Terminal. No password is needed on this Mac.</p><Clone repo={r.name} place={has ? null : d?.place} />
      <p>Or connect a project you already have:</p><CopyLine text={`git remote add nook ${r.clone_url}`} />
    </Sheet>
  )
}

function PickEditor({ d, close, client }: { d: LocalFolders; close: (v?: boolean) => void; client: QueryClient }) {
  const [name, setName] = useState(d.editors[0])
  return <FormSheet title="Which editor do you use?" yes="Open" close={close} save={async () => { await api('PUT', '/folders', { editor: name }); await again(client) }}><p>Nook remembers this. You can change it in Folder settings.</p>{d.editors.map((n) => <Choice key={n} name="editor" value={n} now={name} set={setName} title={EDITOR[n] ?? n} text="" />)}</FormSheet>
}
const settings = (d: LocalFolders) => open((close) => <FolderSettings d={d} close={close} />)
function FolderSettings({ d, close }: { d: LocalFolders; close: (v?: boolean) => void }) {
  const client = useQueryClient(), [roots, setRoots] = useState(d.roots.join('\n')), [name, setName] = useState(d.editor ?? '')
  return (
    <FormSheet title="Folder settings" yes="Save" close={close} save={async () => { await api('PUT', '/folders', { roots: roots.split('\n'), ...(name ? { editor: name } : {}) }); await again(client); toast('Saved') }}>
      <div className="space-y-1.5"><label htmlFor="roots" className="block text-[14px] font-medium text-ink">Where your projects are</label><textarea id="roots" rows={3} autoFocus spellCheck={false} value={roots} onChange={(e) => setRoots(e.target.value)} className={cn(field, 'py-2 font-mono text-[14px]')} /><p className="text-xs text-ink-muted">One folder per line. Nook looks in these, and in the folders inside them, for copies of your repos. It never changes them.</p></div>
      {d.editors.length > 0 && <div className="space-y-1.5"><label htmlFor="editor" className="block text-[14px] font-medium text-ink">Editor</label><select id="editor" value={name} onChange={(e) => setName(e.target.value)} className={cn(field, 'h-9')}>{!d.editor && <option value="">Ask the first time</option>}{d.editors.map((n) => <option key={n} value={n}>{EDITOR[n] ?? n}</option>)}</select></div>}
    </FormSheet>
  )
}

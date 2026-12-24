// Full backups: where they go, what is in them, and getting things back.
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Archive, ArchiveRestore, CircleCheck, Database, FolderGit2, FolderOpen, HardDrive, Loader2, LockKeyhole, TriangleAlert } from 'lucide-react'
import { api, type BackupContents, type Full, q } from '../lib/api'
import { cn, memory, plural, size } from '../lib/format'
import { useTitle } from '../components/Layout'
import { Act, ask, Badge, Button, Card, Choice, Field, field, FormSheet, H2, Head, Loading, Mono, Notice, open, Page, Problem, Row, Sheet, Sub, Switch, toast, When } from '../components/ui'
import { at } from '../lib/links'

const bytes = (n: number) => (n >= 1e9 ? memory(n) : size(n))
const and = (xs: string[]) => (xs.length > 1 ? `${xs.slice(0, -1).join(', ')} and ${xs.at(-1)}` : xs[0] ?? '')
const ON_ITS_WAY = 'What was there before is kept.'

export default function BackupPage() {
  useTitle('Backup')
  const client = useQueryClient(), go = useNavigate()
  const { data: f, error } = useQuery({ ...q.full(), refetchInterval: (x) => (x.state.data?.job?.busy ? 700 : 4000) })
  const again = () => client.invalidateQueries({ queryKey: ['full'] })
  // Something was restored: everything this page's neighbours show may have changed.
  const busy = !!f?.job?.busy, before = useRef(busy), mark = f?.restored?.at, had = useRef(mark)
  useEffect(() => {
    if ((before.current && !busy) || (f && had.current !== mark)) client.invalidateQueries({ predicate: (x) => x.queryKey[0] !== 'full' })
    before.current = busy; if (f) had.current = mark
  }, [busy, mark, f, client])
  if (!f) return <Page>{error ? <Problem error={error} /> : <Loading />}</Page>
  const set = !!f.folder && f.password
  const run = async () => { await api('POST', '/full/run'); await again() }
  const restore = (file: string) => open<boolean>((close) => <Restore file={file} close={close} />, 'max-w-xl').then(again)
  const other = () => open<string>((close) => <OtherFile close={close} />).then((x) => { if (x) restore(x) })
  return (
    <Page className="max-w-4xl">
      <Head title="Backup">
        <Button icon={ArchiveRestore} onClick={other} disabled={busy}>Restore from a file</Button>
        {set && <Act look="primary" icon={Archive} act={run} disabled={busy || f.away}>Back up now</Act>}
      </Head>
      {f.restored && <Restored m={f.restored} again={again} />}
      {f.job && <Job f={f} go={go} />}
      {!set ? <Setup f={f} again={again} /> : <>
        <Status f={f} again={again} />
        <Included f={f} again={again} />
        <section className="space-y-3">
          <H2>Your backups</H2>
          {!f.files.length ? <Card className="px-4 py-6 text-center text-ink-muted">{f.away ? `Connect the drive “${f.drive}” to see them.` : 'There are none in this folder yet.'}</Card> : (
            <Card><ul>{f.files.map((x) => (
              <Row key={x.path} className="flex-wrap sm:flex-nowrap"><LockKeyhole className="h-4 w-4 flex-shrink-0 text-ink-muted" aria-hidden />
                <div className="min-w-0 flex-1"><div className="flex flex-wrap items-center gap-2"><span className="font-medium">{new Date(x.at * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}</span>{x.status === 'partial' && <Badge tone="warn">Something is missing</Badge>}</div>
                  <Sub><span>{bytes(x.size)}</span>{x.detail && <span>{plural(x.detail.repos, 'repo')}</span>}{!!x.detail?.databases.length && <span className="truncate">{and(x.detail.databases)}</span>}</Sub></div>
                <Act small look="ghost" icon={FolderOpen} act={() => api('POST', '/full/show', { file: x.path })}>Show in Finder</Act>
                <Button small icon={ArchiveRestore} disabled={busy} onClick={() => restore(x.path)}>Restore…</Button></Row>
            ))}</ul></Card>
          )}
        </section>
      </>}
    </Page>
  )
}

// ---------- what is going on ----------
function Job({ f, go }: { f: Full; go: (to: string) => void }) {
  const j = f.job!, r = j.result
  if (j.busy) return <Card className="flex items-center gap-3 px-5 py-4" role="status"><Loader2 className="h-4 w-4 flex-shrink-0 animate-spin text-run" aria-hidden /><div className="min-w-0 flex-1"><div className="font-medium">{j.kind === 'backup' ? 'Backing up' : 'Restoring'}</div><div className="text-[13px] text-ink-muted">{j.text}{!!j.done && ` ${bytes(j.done)}`}</div></div></Card>
  if (j.error) return <Notice tone="bad" role="alert"><b className="font-semibold">{j.kind === 'backup' ? "The backup didn't work." : "The restore didn't work. What you had is still there."}</b> {j.error}</Notice>
  if (r?.repo) return <Notice tone="ok" role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1"><span className="flex-1">{r.repo} is back{r.secrets ? `, with its ${plural(r.secrets, 'secret')}` : ''}. Its GitHub backup and Mac jobs are off until you turn them on.</span><Button small onClick={() => go(at(r.repo!))}>Open {r.repo}</Button></Notice>
  if (r?.database) return <Notice tone="ok" role="status">{r.database} is restored. {r.kept?.length ? <>What was there before is kept in the same container, as {and(r.kept)}.</> : ''}</Notice>
  return null
}

function Restored({ m, again }: { m: NonNullable<Full['restored']>; again: () => Promise<unknown> }) {
  return (
    <Card className="space-y-3 p-5" role="status">
      <div className="flex items-start gap-3"><CircleCheck className="mt-0.5 h-5 w-5 flex-shrink-0 text-ok" aria-hidden /><div className="space-y-1"><h2 className="font-semibold">Nook is back as it was on {new Date(m.made * 1000).toLocaleString(undefined, { dateStyle: 'long', timeStyle: 'short' })}</h2>
        <p className="text-ink-muted [overflow-wrap:anywhere]">What was here before is in <Mono className="text-ink">{m.aside}</Mono>. Delete that folder once you're sure you don't need it.</p></div></div>
      {m.kept.length > 0 && <p className="text-[13px] text-ink-muted [overflow-wrap:anywhere]">Earlier databases are kept in their containers, as {and(m.kept)}.</p>}
      {m.problems.map((p) => <Notice key={p}>{p}</Notice>)}
      <p className="text-[13px] text-ink-muted">If an app says its version isn't on this Mac, run its pipeline to make it again.</p>
      <Act small act={async () => { await api('DELETE', '/full/restored'); await again() }}>Got it</Act>
    </Card>
  )
}

// ---------- setting up ----------
function Place({ f, value, set }: { f: Full; value: string; set: (v: string) => void }) {
  const drives = f.drives.filter((d) => d.writable), known = drives.some((d) => value === `${d.path}/Nook`)
  const [own, setOwn] = useState(!drives.length || (!!value && !known))
  return (
    <fieldset className="space-y-2"><legend className="mb-1.5 text-[13px] font-medium">Where to keep them</legend>
      {drives.map((d) => <Choice key={d.path} name="place" value={d.path} now={own ? '' : value.replace(/\/Nook$/, '')} set={() => { setOwn(false); set(`${d.path}/Nook`) }} title={d.name} text={`A drive with ${memory(d.free)} free`} />)}
      {drives.length > 0 && <Choice name="place" value="own" now={own ? 'own' : ''} set={() => { setOwn(true); set('') }} title="Another folder" text="Anywhere on this Mac or a connected drive" />}
      {own && <Field label="Folder" mono required placeholder="/Volumes/My Drive/Nook" value={value} onChange={(e) => set(e.target.value)} hint={drives.length ? undefined : 'No external drive is connected. You can start with a folder on this Mac, such as ~/Backups/Nook, and change it when you have one.'} />}
    </fieldset>
  )
}
function Password({ one, two, setOne, setTwo }: { one: string; two: string; setOne: (v: string) => void; setTwo: (v: string) => void }) {
  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Backup password" type="password" autoComplete="new-password" required minLength={10} value={one} onChange={(e) => setOne(e.target.value)} hint="At least 10 characters" />
        <Field label="Type it again" type="password" autoComplete="new-password" required value={two} onChange={(e) => setTwo(e.target.value)} />
      </div>
      <Notice>Write it down somewhere that isn't on this Mac. Without it, nobody can open your backups, and it can't be reset.</Notice>
    </div>
  )
}
const same = (one: string, two: string) => { if (one !== two) throw new Error("The two passwords aren't the same.") }

function Setup({ f, again }: { f: Full; again: () => Promise<unknown> }) {
  const [folder, setFolder] = useState(f.folder ?? ''), [one, setOne] = useState(''), [two, setTwo] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const save = async (e: React.FormEvent) => {
    e.preventDefault(); setError('')
    if (!folder) return setError('Choose where to keep your backups.')
    setBusy(true)
    try { same(one, two); await api('PATCH', '/full', { folder, password: one }); await api('POST', '/full/run'); await again() } catch (x) { setError((x as Error).message) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5 sm:p-6">
      <form className="space-y-5" onSubmit={save}>
        <div className="space-y-1"><h2 className="text-base font-semibold">Keep a full copy of everything</h2><p className="text-ink-muted">GitHub only has each repo's main branch. A full backup also has your other branches, secrets, run history and app databases, in one encrypted file.</p></div>
        <Place f={f} value={folder} set={setFolder} />
        <Password {...{ one, two, setOne, setTwo }} />
        {error && <Notice tone="bad" role="alert">{error}</Notice>}
        <Button type="submit" look="primary" icon={Archive} aria-busy={busy || undefined}>Save and make the first backup</Button>
      </form>
    </Card>
  )
}

function Status({ f, again }: { f: Full; again: () => Promise<unknown> }) {
  const failed = f.last?.status === 'failed', partial = f.last?.status === 'partial', bad = failed || f.late || !f.good
  const change = async (data: Record<string, unknown>, said = 'Saved') => { await api('PATCH', '/full', data); await again(); toast(said) }
  return (
    <Card>
      <div className="flex flex-wrap items-start gap-3 p-5">
        {bad || partial ? <TriangleAlert className="mt-0.5 h-5 w-5 flex-shrink-0 text-warn" aria-hidden /> : <CircleCheck className="mt-0.5 h-5 w-5 flex-shrink-0 text-ok" aria-hidden />}
        <div className="min-w-0 flex-1 space-y-1">
          <h2 className="font-semibold">{!f.good ? "You don't have a full backup yet" : <>Last backup <When t={f.good} /></>}</h2>
          <Sub><span className="inline-flex min-w-0 items-center gap-1.5"><HardDrive className="h-3.5 w-3.5 flex-shrink-0" aria-hidden /><Mono className="min-w-0 [overflow-wrap:anywhere]">{f.folder}</Mono></span>{!bad && !partial && <span>Encrypted, and checked that it opens</span>}</Sub>
        </div>
        <div className="flex gap-1">
          <Button small look="ghost" onClick={() => open<boolean>((close) => <ChangeFolder f={f} close={close} />).then((x) => { if (x) { again(); toast('Saved') } })}>Change folder</Button>
          <Button small look="ghost" onClick={() => open<boolean>((close) => <ChangePassword close={close} />).then((x) => { if (x) { again(); toast('New backups use the new password') } })}>Change password</Button>
        </div>
      </div>
      {(failed || partial || f.away || f.same_disk) && <div className="space-y-2 px-5 pb-5">
        {failed && !f.job && <Notice tone="bad">The last try, <When t={f.last!.at} />, didn't work. {f.last!.error}</Notice>}
        {partial && f.last!.detail.problems?.map((p) => <Notice key={p}>{p}</Notice>)}
        {f.away && <Notice>The drive “{f.drive}” isn't connected.{f.auto ? ' When you connect it, Nook makes a backup if one is due.' : ''}</Notice>}
        {f.same_disk && <Notice>This folder is on the same disk as Nook. It helps if something is deleted by mistake, but not if the disk fails or this Mac is lost. Move it to an external drive when you have one.</Notice>}
      </div>}
      <div className="grid gap-5 border-t bg-surface-subtle p-5 sm:grid-cols-[1fr_auto_auto]">
        <Switch on={f.auto} title="Back up by itself" set={(v) => change({ auto: v }, v ? 'Nook will back up by itself' : 'Automatic backups are off')}>While Nook is open and the folder can be reached. You're told if it fails, or if a week goes by without one.</Switch>
        <Pick label="How often" value={f.every} set={(v) => change({ every: v })} options={[[1, 'Every day'], [7, 'Every week']]} />
        <Pick label="Keep the newest" value={f.keep} set={(v) => change({ keep: v })} options={[...new Set([3, 5, 10, 20, 50, f.keep])].sort((a, b) => a - b).map((n) => [n, plural(n, 'backup')])} />
      </div>
    </Card>
  )
}
function Pick({ label, value, set, options }: { label: string; value: number; set: (v: number) => Promise<unknown>; options: [number, string][] }) {
  return <label className="flex flex-col gap-1.5 text-[13px] font-medium">{label}<select value={value} onChange={(e) => { set(Number(e.target.value)).catch((x) => toast(x.message, true)) }} className={cn(field, 'h-8 w-36 px-2 text-[13px] font-normal')}>{options.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>
}
function ChangeFolder({ f, close }: { f: Full; close: (v?: boolean) => void }) {
  const [folder, setFolder] = useState(f.folder ?? '')
  return <FormSheet title="Change folder" yes="Save" close={close} save={async () => { if (!folder) throw new Error('Choose where to keep your backups.'); await api('PATCH', '/full', { folder }) }}><Place f={f} value={folder} set={setFolder} /><p className="text-[13px]">Backups you already have stay where they are.</p></FormSheet>
}
function ChangePassword({ close }: { close: (v?: boolean) => void }) {
  const [one, setOne] = useState(''), [two, setTwo] = useState('')
  return <FormSheet title="Change password" yes="Save" close={close} save={async () => { same(one, two); await api('PATCH', '/full', { password: one }) }}><p>Backups you already have still need the old password.</p><Password {...{ one, two, setOne, setTwo }} /></FormSheet>
}

// ---------- what is in them ----------
function Included({ f, again }: { f: Full; again: () => Promise<unknown> }) {
  const [busy, setBusy] = useState('')
  return (
    <section className="space-y-3">
      <H2>What gets saved</H2>
      <Card>
        <ul>
          <Row><FolderGit2 className="h-4 w-4 flex-shrink-0 text-ink-muted" aria-hidden /><div className="min-w-0 flex-1"><span className="font-medium">All of Nook</span><Sub><span>{plural(f.repos, 'repo')} with every branch and tag</span><span>secrets</span><span>runs and logs</span><span>files your apps keep</span></Sub></div><Badge tone="ok">Always</Badge></Row>
          {f.databases?.map((d) => (
            <Row key={d.name}><Database className="h-4 w-4 flex-shrink-0 text-ink-muted" aria-hidden />
              <label className={cn('flex min-w-0 flex-1 items-center gap-3', d.postgres && 'cursor-pointer')}>
                <span className="min-w-0 flex-1"><span className="font-medium [overflow-wrap:anywhere]">{d.name}</span><Sub><span>{d.postgres ? 'PostgreSQL' : "Nook can't save this kind"}</span>{!d.running && <span>{d.image ? 'Off' : "Not on this Mac"}{d.postgres ? ': start it to save its data' : ''}</span>}</Sub></span>
                {d.postgres && <input type="checkbox" checked={d.on} disabled={busy === d.name} aria-label={`Save ${d.name}`} className="h-4 w-4 accent-brand-600" onChange={async (e) => { setBusy(d.name); try { await api('PATCH', '/full', { database: d.name, on: e.target.checked }); await again() } catch (x) { toast((x as Error).message, true) } finally { setBusy('') } }} />}
              </label></Row>
          ))}
          {!f.databases && <Row className="text-ink-muted"><Database className="h-4 w-4 flex-shrink-0" aria-hidden />Docker isn't running, so app databases can't be saved now.</Row>}
        </ul>
        <p className="border-t bg-surface-subtle px-4 py-3 text-[13px] text-ink-muted">Not included: work in your own folders that you haven't pushed to Nook, and anything an app keeps in your browser, such as a password vault's logins.</p>
      </Card>
    </section>
  )
}

// ---------- restoring ----------
function OtherFile({ close }: { close: (v?: string) => void }) {
  const [path, setPath] = useState('')
  return <form onSubmit={(e) => { e.preventDefault(); close(path.trim()) }}><Sheet title="Restore from a file" foot={<><Button onClick={() => close()}>Cancel</Button><Button type="submit" look="primary">Next</Button></>}><Field label="Backup file" mono required autoFocus placeholder="/Volumes/My Drive/Nook/Nook 2026-01-31 09-00-00.nookbackup" value={path} onChange={(e) => setPath(e.target.value)} hint="In Finder, select the file and press ⌥⌘C to copy its address, then paste it here." /></Sheet></form>
}
function Restore({ file, close }: { file: string; close: (v?: boolean) => void }) {
  const [password, setPassword] = useState(''), [busy, setBusy] = useState(false), [error, setError] = useState(''), [c, setC] = useState<BackupContents>(), [data, setData] = useState(true)
  const start = async (what: string, name?: string) => { await api('POST', '/full/restore', { token: c!.token, what, name, data }); close(true) }
  if (!c) return (
    <form onSubmit={async (e) => { e.preventDefault(); if (busy) return; setBusy(true); setError(''); try { setC(await api<BackupContents>('POST', '/full/open', { file, password })) } catch (x) { setError((x as Error).message) } finally { setBusy(false) } }}>
      <Sheet title="Open this backup" foot={<><Button onClick={() => close()}>Cancel</Button><Button type="submit" look="primary" aria-busy={busy || undefined}>Open</Button></>}>
        <p className="text-[13px] [overflow-wrap:anywhere]">{file.split('/').at(-1)}</p>
        <Field label="Its password" type="password" autoComplete="off" required autoFocus value={password} onChange={(e) => setPassword(e.target.value)} />
        {error && <Notice tone="bad" role="alert">{error}</Notice>}
      </Sheet>
    </form>
  )
  const extra = c.databases.length + c.volumes.length
  return (
    <Sheet title={`Backup from ${new Date(c.made * 1000).toLocaleString(undefined, { dateStyle: 'long', timeStyle: 'short' })}`} foot={<Button onClick={() => close()}>Close</Button>}>
      <p className="text-[13px]">Made on {c.mac}. Nothing changes until you choose something to restore.</p>
      {c.problems.map((p) => <Notice key={p}>{p}</Notice>)}
      {c.repos.length > 0 && <div className="space-y-2"><H2>One repo</H2><ul className="overflow-hidden rounded-lg border">{c.repos.map((r) => (
        <Row key={r.name}><div className="min-w-0 flex-1"><span className="font-medium text-ink">{r.name}</span><Sub><span>{plural(r.branches, 'branch', 'branches')}</span><span>{plural(r.tags, 'tag')}</span><span>{bytes(r.size)}</span></Sub></div><Act small act={() => start('repo', r.name)} aria-label={`${r.here ? 'Restore a copy of' : 'Restore'} ${r.name}`}>{r.here ? 'Restore a copy' : 'Restore'}</Act></Row>
      ))}</ul><p className="text-[13px] text-ink-muted">A repo you still have isn't touched: the copy gets its own name.</p></div>}
      {c.databases.length > 0 && <div className="space-y-2"><H2>One database</H2><ul className="overflow-hidden rounded-lg border">{c.databases.map((d) => (
        <Row key={d.name}><div className="min-w-0 flex-1"><span className="font-medium text-ink">{d.name}</span><Sub><span>{and(d.databases)}</span><span>{bytes(d.size)}</span></Sub></div>
          <Act small aria-label={`Restore ${d.name}`} act={async () => { if (await ask({ title: `Restore ${d.name}?`, text: `The app that uses it goes back to the data from this backup. ${ON_ITS_WAY} Anyone connected is cut off for a moment.`, yes: 'Restore', danger: true })) await start('database', d.name) }}>Restore</Act></Row>
      ))}</ul></div>}
      <div className="space-y-3 rounded-lg border p-4"><H2>Everything</H2>
        <p className="text-[13px]">{c.empty ? 'Sets up this Nook as it was: ' : 'Puts all of Nook back as it was: '}repos, secrets, settings and run history. Nook restarts by itself. {!c.empty && 'What you have now is moved to a folder, not deleted.'}</p>
        {extra > 0 && <label className="flex cursor-pointer items-start gap-2.5 text-[13px]"><input type="checkbox" checked={data} onChange={(e) => setData(e.target.checked)} className="mt-0.5 h-4 w-4 accent-brand-600" /><span>Also restore {and([...c.databases.map((d) => d.name), ...c.volumes.map((v) => `the files of ${v.app}`)])}</span></label>}
        <Act look="danger" icon={ArchiveRestore} act={async () => {
          if (await ask({ title: 'Restore everything?', text: `Nook goes back to how it was when this backup was made. Newer pushes, runs and settings move to a folder in Nook's data. ${data && extra ? 'Your apps go back to the data from this backup too.' : ''}`, yes: 'Restore everything', danger: true, type: c.empty ? undefined : 'restore' })) await start('all')
        }}>Restore everything</Act>
      </div>
    </Sheet>
  )
}

// Everything that runs, in one place.
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { type QueryClient, useQuery, useQueryClient } from '@tanstack/react-query'
import { AppWindow, Bell, BellOff, Boxes, ChevronRight, Eye, EyeOff, Globe, Pencil, Play, Plus, RotateCcw, ScrollText, Square, Trash2 } from 'lucide-react'
import { api, type AppFull, get, type Program, q, qs, type Watched, type WatchState } from '../lib/api'
import { at } from '../lib/links'
import { bare, cn, memory } from '../lib/format'
import { PHONE } from '../lib/phone'
import { useTitle } from '../components/Layout'
import { AppLinkCard, ShareButton } from '../components/Share'
import { OpenDocker } from '../components/OpenDocker'
import { FolderLine } from '../components/Folder'
import { AppBadge, AppLink, Mark, showLog, WATCH } from '../components/status'
import { Act, ask, Badge, Button, button, Card, Dot, Empty, Field, FormSheet, H2, Head, Loading, Mono, Notice, open, Out, Page, Problem, Row, Sub, toast, When } from '../components/ui'
import { useRepo } from './Repo'

const TYPE = { docker: 'Docker', static: 'Static site', process: 'Mac process' }
const KIND = { nook: 'Deployed by Nook', docker: 'Docker app', background: 'Background program', site: 'Web address' }
const SINCE: Record<WatchState, string> = { up: 'Started', down: 'Went down', updating: 'Began updating', stopped: 'Stopped', unknown: 'Last known' }
const refresh = (c: QueryClient) => Promise.all(['watch', 'apps', 'repo', 'overview', 'status', 'attention'].map((k) => c.invalidateQueries({ queryKey: [k] })))

// ---------- an app that Nook deployed ----------
export function AppCard({ a, flat }: { a: AppFull; flat?: boolean }) {
  const client = useQueryClient(), old = a.releases.filter((v) => v.status !== 'removed')
  const act = async (what: string, said: string, data?: unknown) => { await api('POST', `/apps/${a.id}/${what}`, data); toast(said); await refresh(client) }
  const Box = flat ? 'div' : Card
  return (
    <Box className={flat ? 'space-y-4' : 'space-y-4 p-5'}>
      {!flat && <div className="flex flex-wrap items-start justify-between gap-3"><div><h2 className="font-semibold">{a.name}</h2><Sub><span>{TYPE[a.type]}</span>{a.status === 'running' && <AppLink port={a.port} />}</Sub></div><AppBadge s={a.status} /></div>}
      {a.note && <Notice tone={a.status === 'running' ? 'warn' : 'bad'}>{a.note}</Notice>}
      <div className="flex flex-wrap gap-2">
        {a.release_id && (a.desired === 'stopped' || !['running', 'deploying'].includes(a.status)) && <Act look="primary" icon={Play} act={() => act('start', 'Starting…')}>Start</Act>}
        {a.status === 'running' && <><Act icon={RotateCcw} act={() => act('start', 'Starting…')}>Restart</Act><Act icon={Square} act={() => act('stop', 'App stopped')}>Stop</Act></>}
        <ShareButton a={a} />
        <Act icon={ScrollText} act={async () => { showLog(a.name, (await get<{ text: string }>(`/apps/${a.id}/log`)).text) }}>Logs</Act>
        <Act look="ghost" icon={Trash2} act={async () => {
          if (!(await ask({ title: `Remove ${a.name}?`, text: a.type === 'docker' ? "The app stops and all its versions are removed. Data in its Docker volumes is kept. Your code isn't touched." : "The app stops and all its versions are removed. Your code isn't touched.", yes: 'Remove app', danger: true }))) return
          await api('DELETE', `/apps/${a.id}`); client.invalidateQueries({ queryKey: ['links'] }); toast('App removed'); await refresh(client)
        }}>Remove</Act>
      </div>
      <AppLinkCard app={a.id} />
      {old.length > 0 && <div className="space-y-2"><h3 className="text-[14px] font-medium text-ink-muted">Versions</h3>
        <ul className="overflow-hidden rounded-lg border bg-surface">{old.map((v) => (
          <Row key={v.id} className="px-3 py-2"><Mark s={v.status === 'ready' ? 'success' : v.status === 'failed' ? 'failed' : 'running'} /><div className="min-w-0 flex-1"><Link className="quiet block truncate font-medium" to={`/run/${v.run_id}`}>{v.message}</Link><Sub><span>#{v.number}</span><When t={v.created} />{v.error && <span>{v.error}</span>}</Sub></div>
            {v.id === a.release_id ? <Badge tone="ok">Current</Badge> : v.status === 'ready' && <Act small act={async () => { if (await ask({ title: `Go back to version #${v.number}?`, text: "The app restarts with that version. If it doesn't start, the current one comes back.", yes: 'Use this version' })) await act('rollback', 'Switching…', { release: v.id }) }}>Use this version</Act>}</Row>
        ))}</ul></div>}
    </Box>
  )
}

export function RepoAppsPage() {
  const r = useRepo(), { data, error } = useQuery({ ...q.apps(r.name), refetchInterval: 2000 })
  useTitle(`Apps · ${r.name}`)
  if (!data) return error ? <Problem error={error} /> : <Loading />
  return data.apps.length ? <div className="space-y-4">{data.apps.map((a) => <AppCard key={a.id} a={a} />)}</div>
    : <Empty title="Nothing deployed yet" icon={Boxes}>{!PHONE && <><p>Add a “deploy:” block to a pipeline, and the app runs here on this Mac.</p><Link className={button('primary')} to={at(r.name, '/pipelines')}>Go to pipelines</Link></>}</Empty>
}

// ---------- everything ----------
const opened = new Set<string>() // which rows are open, kept while moving between pages
let hiddenToo = false

export function AppsPage() {
  useTitle('Apps')
  const client = useQueryClient(), [, redraw] = useState(0), { data: d, error } = useQuery({ ...q.watch(), refetchInterval: 2500 }), { data: apps } = useQuery({ ...q.apps(''), refetchInterval: 2500 })
  if (!d) return <Page>{error ? <Problem error={error} /> : <Loading />}</Page>
  const seen = d.items.filter((i) => hiddenToo || !i.hidden), hidden = d.items.filter((i) => i.hidden).length, by = (...s: WatchState[]) => seen.filter((i) => s.includes(i.state))
  const down = by('down'), noDocker = d.docker === false, waits = (i: Watched) => noDocker && i.state === 'unknown' && i.kind !== 'site', on = by('up', 'updating', 'unknown').filter((i) => !waits(i)), waiting = seen.filter(waits), off = by('stopped'), apps_ = on.filter((i) => i.kind !== 'background'), background = on.filter((i) => i.kind === 'background'), tuck = off.filter((i) => i.kind === 'docker' && !i.hidden), bad = down.length > 0 || noDocker
  const head = !d.ready ? 'Looking at your apps…' : down.length ? `${down.length === 1 ? down[0].name + ' is' : down.length + ' apps are'} down` : noDocker ? "Docker isn't running" : !on.length ? 'Nothing is running' : off.length ? 'Nothing is down' : 'Everything is running'
  const list = (items: Watched[]) => <Card><ul>{items.map((i) => <WatchRow key={i.key} i={i} app={apps?.apps.find((a) => `app:${a.id}` === i.key)} waits={waits(i)} />)}</ul></Card>
  return (
    <Page>
      <Head title="Apps"><Link className={button('outline')} to="/apps/links"><Globe className="h-3.5 w-3.5" aria-hidden />Public links</Link>{!PHONE && <Button icon={Plus} onClick={() => open((close) => <AddSite close={close} client={client} />)}>Watch a web address</Button>}</Head>
      <Card className="flex flex-wrap items-center justify-between gap-4 px-5 py-4" role="status">
        <div className="flex items-center gap-3"><Dot tone={!d.ready ? 'idle' : bad ? 'bad' : 'ok'} className="h-2.5 w-2.5" /><div><b className="text-base font-semibold">{head}</b>{noDocker && !down.length && <p className="text-ink-secondary">Your Docker apps are off until you open it.</p>}<Sub><span>{on.length} running</span>{d.disk && <span className={d.disk.low ? 'font-medium text-bad' : ''}>{d.disk.free_gb} GB of disk space free ({d.disk.used_pct}% full)</span>}</Sub></div></div>
        <div className="flex flex-wrap items-center gap-2">
          {noDocker && !down.length && <OpenDocker />}
          <Act small icon={d.alerts ? Bell : BellOff} act={async () => { await api('PUT', '/watch/alerts', { on: !d.alerts }); toast(d.alerts ? 'Notifications are off' : 'Nook will tell you when an app goes down'); await refresh(client) }}>Mac notifications {d.alerts ? 'on' : 'off'}</Act>
          {d.alerts && <Act small act={async () => { await api('POST', '/watch/test'); toast("Sent. If you don't see it, allow notifications for Script Editor in System Settings.") }}>Send a test</Act>}
        </div>
      </Card>
      {noDocker && down.length > 0 && <Notice className="flex flex-wrap items-center justify-between gap-3"><p>Docker isn't running. Your Docker apps are off until you open it.</p><OpenDocker /></Notice>}
      {down.length > 0 && <div className="space-y-3"><H2>Down</H2>{list(down)}</div>}
      {apps_.length > 0 && <div className="space-y-3"><H2>Running</H2>{list(apps_)}</div>}
      {waiting.length > 0 && <div className="space-y-3"><H2>Off for now</H2>{list(waiting)}</div>}
      {background.length > 0 && <div className="space-y-3"><H2>Background programs</H2>{list(background)}</div>}
      {d.programs.length > 0 && <div className="space-y-3"><H2>Open when needed</H2><Card><ul>{d.programs.map((p) => <ProgramRow key={p.key} p={p} />)}</ul></Card></div>}
      {d.ready && !seen.length && !d.programs.length && <Empty title="No apps yet" icon={Boxes}><p>An app appears here when a pipeline deploys it, or when you start one with Docker. You can also add a web address to watch.</p></Empty>}
      {off.length > 0 && <div className="space-y-3">
        <div className="flex items-center justify-between gap-3"><button type="button" aria-expanded={opened.has('off')} onClick={() => { opened[opened.has('off') ? 'delete' : 'add']('off'); redraw((n) => n + 1) }} className="flex items-center gap-1.5 rounded"><ChevronRight className={cn('h-4 w-4 text-ink-muted transition-transform', opened.has('off') && 'rotate-90')} aria-hidden /><H2>Not running</H2><Badge tone="idle">{off.length}</Badge></button>
          {tuck.length > 0 && <Act small look="ghost" icon={EyeOff} aria-label={`Hide ${tuck.length === 1 ? tuck[0].name : `these ${tuck.length}`}`} act={async () => {
            if (!(await ask({ title: `Hide ${tuck.length === 1 ? tuck[0].name : `${tuck.length} apps`}?`, text: `${tuck.map((i) => i.name).join(', ')}. Nothing is deleted. Nook leaves them off this page and stops telling you about them, even if they run again. You can show them again at the bottom of the page.`, yes: 'Hide' }))) return
            for (const i of tuck) await api('PATCH', '/watch', { key: i.key, hidden: true })
            await refresh(client)
          }}>Hide</Act>}</div>
        {opened.has('off') && list(off)}</div>}
      {hidden > 0 && <Button small look="ghost" onClick={() => { hiddenToo = !hiddenToo; redraw((n) => n + 1) }}>{hiddenToo ? 'Leave out' : 'Show'} {hidden} hidden</Button>}
      {d.events.length > 0 && <div className="space-y-3"><H2>Recent changes</H2><Card><ul>{d.events.map((e) => <Row key={e.id} className="py-2.5"><Dot tone={WATCH[e.state][1]} /><div className="min-w-0 flex-1">{e.name} {{ up: 'started running', down: 'went down', stopped: 'was stopped' }[e.state]}{e.state === 'down' && e.note && <p className="text-[14px] text-ink-muted">{e.note}</p>}</div><span className="text-[14px] text-ink-muted"><When t={e.at} /></span></Row>)}</ul></Card></div>}
    </Page>
  )
}

function WatchRow({ i, app, waits }: { i: Watched; app?: AppFull; waits?: boolean }) {
  const client = useQueryClient(), [on, setOn] = useState(opened.has(i.key)), parts = i.parts ?? [], code = i.repo ?? i.buttons[0]?.repo ?? i.locked[0]?.repo
  const links = [...(i.url ? [[i.url, bare(i.url)]] : i.state === 'stopped' || waits ? [] : (i.ports ?? []).map((p) => [`http://localhost:${p}`, `localhost:${p}`])), ...(i.link ? [[i.link, 'Control page']] : [])]
  const set = (data: Record<string, unknown>) => api('PATCH', '/watch', { key: i.key, ...data }).then(() => refresh(client))
  return (
    <li className="[&:not(:first-child)]:border-t">
      <div className="relative flex flex-wrap items-center gap-x-4 gap-y-1.5 px-4 py-3 transition-colors hover:bg-surface-subtle">
        <button type="button" aria-expanded={on} onClick={() => { opened[on ? 'delete' : 'add'](i.key); setOn(!on) }} className="flex min-w-0 flex-1 items-center gap-3 rounded text-left after:absolute after:inset-0 focus-visible:ring-0 focus-visible:after:rounded focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-brand-400">
          <ChevronRight className={cn('h-4 w-4 flex-shrink-0 text-ink-muted transition-transform duration-100', on && 'rotate-90')} aria-hidden />
          <span className="min-w-0"><span className="block truncate font-medium">{i.name}</span>
            <Sub><span>{KIND[i.kind]}</span>{i.repo && i.repo !== i.name && <span>{i.repo}</span>}{parts.length > 1 && <span>{parts.length} containers</span>}{i.state === 'up' && i.mem && <span>{memory(i.mem)} memory</span>}{i.kind === 'background' && i.seen && <span>active <When t={i.seen} /></span>}{i.state === 'up' && i.ms != null && <span>answered in {i.ms} ms</span>}{i.hidden && <span>Hidden</span>}</Sub>
            {i.state === 'down' && i.note && <span className="block text-[14px] text-bad">{i.note}</span>}</span>
        </button>
        <span className="relative z-10 flex flex-wrap gap-x-4 gap-y-1 text-[14px] empty:hidden max-sm:order-last max-sm:basis-full max-sm:pl-7">{links.map(([u, t]) => <Out key={u + t} href={u}>{t}</Out>)}</span>
        {i.busy ? <Badge tone="run"><Dot tone="run" pulse className="h-1.5 w-1.5" />{i.busy.replace('…', '')}</Badge> : <Badge tone={WATCH[i.state][1]}><Dot tone={WATCH[i.state][1]} pulse={i.state === 'updating'} className="h-1.5 w-1.5" />{waits ? 'Off' : WATCH[i.state][0]}</Badge>}
      </div>
      {on && <div className="space-y-4 border-t bg-surface-subtle px-4 py-4 sm:pl-11">
        {i.about && <p className="text-ink-secondary">{i.about}</p>}
        {i.note && !waits && !['stopped', 'down'].includes(i.state) && <Notice>{i.note}</Notice>}
        <Sub><span>{i.kind === 'site' && i.state === 'up' ? 'Watched without problems since' : SINCE[i.state]} <When t={i.since} /></span>{i.state === 'up' && i.cpu != null && <span>{i.cpu}% of one processor core</span>}</Sub>
        {code && <FolderLine repo={code} />}
        {i.kind === 'background' && <p className="text-[14px] text-ink-muted">Nook only watches this one: it can't start or stop it, and doesn't read what it writes. <Link className="link font-medium" to={at(i.repo!, '', { path: i.folder })}>See its code</Link></p>}
        <Doing i={i} />
        {i.kind === 'nook' ? app && <AppCard a={app} flat /> : i.kind === 'docker' && <ul className="overflow-hidden rounded-lg border bg-surface">{parts.map((c) => <Row key={c.container} className="px-3 py-2"><Dot tone={WATCH[c.state][1]} /><div className="min-w-0 flex-1"><span className="font-medium">{c.name}</span><Sub><span>{WATCH[c.state][0]}</span>{c.container !== c.name && <Mono>{c.container}</Mono>}</Sub></div><Act small look="ghost" icon={ScrollText} aria-label={`Logs of ${c.name}`} act={async () => { showLog(c.container, (await get<{ text: string }>(`/watch/log${qs({ key: i.key, container: c.container })}`)).text) }}>Logs</Act></Row>)}</ul>}
        <div className="flex flex-wrap gap-2">
          <Act small look="ghost" icon={i.alert ? Bell : BellOff} act={() => set({ alert: !i.alert })}>{i.alert ? 'Notifications on' : 'Notifications off'}</Act>
          {!PHONE && <Button small look="ghost" icon={Pencil} onClick={() => open((close) => <EditWatch i={i} close={close} save={set} />)}>Edit</Button>}
          {i.kind === 'site' && <Act small look="ghost" icon={Trash2} act={async () => { if (await ask({ title: `Stop watching ${i.name}?`, text: "Nook no longer checks this address. The site itself isn't touched.", yes: 'Stop watching' })) { await api('DELETE', `/watch/sites/${i.key.slice(5)}`); toast('No longer watched'); await refresh(client) } }}>Stop watching</Act>}
          {i.kind === 'docker' && <Act small look="ghost" icon={i.hidden ? Eye : EyeOff} act={async () => { await set({ hidden: !i.hidden }); if (!i.hidden) toast('Hidden. You can show it again at the bottom of the page.') }}>{i.hidden ? 'Show again' : 'Hide'}</Act>}
        </div>
      </div>}
    </li>
  )
}

/** A program that is only opened when you need it: never "down", and never a notification. */
function ProgramRow({ p }: { p: Program }) {
  const client = useQueryClient(), up = p.state === 'up'
  const act = async (action: string) => { await api('POST', '/watch/do', { key: p.key, action, sha: p.sha }); if (action === 'open') toast('Opening Xcode…'); await refresh(client) }
  return (
    <li className="[&:not(:first-child)]:border-t">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2.5 px-4 py-3">
        <AppWindow className="h-4 w-4 flex-shrink-0 text-ink-muted" aria-hidden />
        <div className="min-w-[12rem] flex-1"><Link className="quiet font-medium" to={at(p.repo, '', { path: p.folder || (p.path ?? '').split('/').slice(0, -1).join('/') })}>{p.name}</Link>
          <Sub><span>{p.kind === 'open' ? 'Xcode project' : 'Program'}</span><span>{p.repo}</span>{up && p.since && <span>started <When t={p.since} /></span>}</Sub>
          {p.about && <p className="mt-0.5 text-[14px] text-ink-secondary">{p.about}</p>}</div>
        {p.busy ? <Badge tone="run"><Dot tone="run" pulse className="h-1.5 w-1.5" />{p.busy.replace('…', '')}</Badge> : p.state !== 'stopped' && <Badge tone="ok"><Dot tone="ok" className="h-1.5 w-1.5" />Running</Badge>}
        {p.kind === 'open' ? <Act small icon={AppWindow} aria-label={`Open ${p.name} in Xcode`} act={() => act('open')}>Open in Xcode</Act>
          : up ? <Act small icon={Square} disabled={!!p.busy} aria-label={`Stop ${p.name}`} act={() => act('stop')}>Stop</Act>
            : p.state === 'elsewhere' ? <span className="text-[14px] text-ink-muted">Started outside Nook</span>
              : p.locked ? <Link className={button('outline', true)} to={at(p.repo, '/settings') + '#buttons'}>Allow in Settings</Link>
                : <Act small icon={Play} disabled={!!p.busy} aria-label={`Start ${p.name}`} act={() => act('start')}>Start</Act>}
      </div>
      {p.result && <div className="px-4 pb-3 sm:pl-12"><Notice tone={p.result.ok ? 'ok' : 'bad'} role="status">{p.result.text} <span className="opacity-75"><When t={p.result.at} /></span>{p.result.output && <Act small look="ghost" className="ml-1 h-auto p-0 underline" act={async () => { showLog(p.name, (await get<{ text: string }>(`/watch/output${qs({ key: p.key })}`)).text) }}>Show output</Act>}</Notice></div>}
    </li>
  )
}

/** Start, stop, restart, and the buttons an app brings itself. */
function Doing({ i }: { i: Watched }) {
  const client = useQueryClient(), off = !!i.busy, n = i.parts?.length ?? 0
  const send = async (data: Record<string, unknown>) => { await api('POST', '/watch/do', { key: i.key, ...data }); await refresh(client) }
  const act = async (action: string) => {
    if (action === 'stop' && !(await ask({ title: `Stop ${i.name}?`, text: `${n > 1 ? `Its ${n} containers stop` : 'It stops'}, and anything that uses it stops working. Its data is kept, and Start brings it back.`, yes: 'Stop' }))) return
    if (action === 'start' && i.ask && !(await ask({ title: `Start all of ${i.name}?`, text: `Nook hasn't seen this app running, so it would start everything in it: ${i.ask.join(', ')}.`, yes: 'Start all' }))) return
    await send({ action })
  }
  const can = i.kind === 'docker' && i.state !== 'unknown'
  return (
    <>
      {i.busy && <Notice tone="run" role="status">{i.busy}</Notice>}
      {i.result && <Notice tone={i.result.ok ? 'ok' : 'bad'} role="status">{i.result.text} <span className="opacity-75"><When t={i.result.at} /></span>{i.result.output && <Act small look="ghost" className="ml-1 h-auto p-0 underline" act={async () => { showLog(i.name, (await get<{ text: string }>(`/watch/output${qs({ key: i.key })}`)).text) }}>Show output</Act>}</Notice>}
      {(can || i.buttons.length > 0) && <div className="flex flex-wrap gap-2">
        {can && (i.state === 'stopped' ? <Act look="primary" icon={Play} disabled={off} act={() => act('start')}>Start</Act> : <><Act icon={RotateCcw} disabled={off} act={() => act('restart')}>Restart</Act><Act icon={Square} disabled={off} act={() => act('stop')}>Stop</Act></>)}
        {i.buttons.map((b) => <Act key={b.repo + b.name} disabled={off} act={async () => { if (!b.confirm || (await ask({ title: `${b.name}?`, text: b.confirm, yes: b.name }))) await send({ action: 'button', repo: b.repo, sha: b.sha, button: b.name }) }}>{b.name}</Act>)}
      </div>}
      {i.locked.map((l) => <div key={l.repo} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-surface px-3.5 py-2.5 text-[14px]"><span className="text-ink-secondary">{l.names.length ? `${l.repo} has its own buttons for this app: ${l.names.join(', ')}.` : `${l.repo} has its own way to start and stop this app.`}</span><Link className={button('outline', true)} to={at(l.repo, '/settings') + '#buttons'}>Allow in Settings</Link></div>)}
    </>
  )
}

function AddSite({ close, client }: { close: (v?: boolean) => void; client: QueryClient }) {
  const [url, setUrl] = useState(''), [name, setName] = useState('')
  return (
    <FormSheet title="Watch a web address" yes="Watch" close={close} save={async () => { await api('POST', '/watch/sites', { url: url.trim(), name }); toast('Watching'); refresh(client) }}>
      <p>Nook opens this page once a minute and tells you if it stops answering.</p>
      <Field label="Address" mono required autoFocus placeholder="https://example.com" value={url} onChange={(e) => setUrl(e.target.value)} /><Field label="Name" optional maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
    </FormSheet>
  )
}
function EditWatch({ i, close, save }: { i: Watched; close: (v?: boolean) => void; save: (d: Record<string, unknown>) => Promise<unknown> }) {
  const [title, setTitle] = useState(i.name), [link, setLink] = useState(i.link ?? '')
  return (
    <FormSheet title={`Edit ${i.name}`} yes="Save" close={close} save={async () => { const t = title.trim(); await save({ title: t === i.original ? '' : t, link: link.trim() }); toast('Saved') }}>
      <Field label="Name" autoFocus maxLength={80} placeholder={i.original} value={title} onChange={(e) => setTitle(e.target.value)} />
      <Field label="Control page" optional mono placeholder="http://127.0.0.1:9090" value={link} onChange={(e) => setLink(e.target.value)} hint="If this app has its own page for managing it, Nook shows a link to it." />
    </FormSheet>
  )
}

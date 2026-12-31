// Sharing an app: the Share button, its form, and what is shown while a link is on.
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { type QueryClient, useQuery, useQueryClient } from '@tanstack/react-query'
import { Clock, Globe, Loader2, Pencil, Power, RefreshCw, X } from 'lucide-react'
import { api, type AppBrief, type PublicLink, q } from '../lib/api'
import { cn, plural, within } from '../lib/format'
import { PHONE } from '../lib/phone'
import { Act, ask, Badge, Button, button, CopyButton, CopyLine, Dot, Field, field, FormSheet, Notice, open, Out, Sheet, Sub, toast } from './ui'

/** Asked for often while something is happening. */
export const useLinks = () => useQuery({ ...q.links(), refetchInterval: (x) => (x.state.data?.links.some((l) => l.step) ? 700 : 5000) })
const again = (c: QueryClient) => c.invalidateQueries({ queryKey: q.links().queryKey })

const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 63).replace(/-+$/, '')
const list = (s: string) => s.split(/[\s,;]+/).filter(Boolean)

const SPANS: [number | null, string][] = [[1, '1 hour'], [24, '24 hours'], [72, '3 days'], [168, '1 week'], [null, 'Only when I turn it off']]
function Span({ value, set, hint }: { value: number | null; set: (v: number | null) => void; hint: string }) {
  return (
    <div className="space-y-1.5">
      <label htmlFor="span" className="block text-[14px] font-medium text-ink">Turn it off after</label>
      <select id="span" aria-describedby="span-h" value={value ?? ''} onChange={(e) => set(e.target.value ? Number(e.target.value) : null)} className={cn(field, 'h-9')}>{SPANS.map(([v, t]) => <option key={t} value={v ?? ''}>{t}</option>)}</select>
      <p id="span-h" className="text-xs text-ink-muted">{hint}</p>
    </div>
  )
}

export const ShareButton = (p: { a: AppBrief }) => (PHONE ? null : <Sharer {...p} />)
function Sharer({ a }: { a: AppBrief }) {
  const { data } = useLinks(), here = data?.links.find((l) => l.app_id === a.id)
  if (!data || (here && (here.state !== 'off' || here.left)) || a.status !== 'running') return null
  return <Button icon={Globe} onClick={() => open((close) => <ShareSheet a={a} before={here} close={() => close()} />, 'max-w-lg')}>Share</Button>
}

function ShareSheet({ a, before, close }: { a: AppBrief; before?: PublicLink; close: () => void }) {
  const client = useQueryClient(), { data: cf } = useQuery(q.cloudflare()), { data } = useLinks()
  const [name, setName] = useState(before && cf?.domain && before.host.endsWith('.' + cf.domain) ? before.host.slice(0, -cf.domain.length - 1) : slug(a.name === 'web' || a.name === 'app' ? a.repo : a.name)), [people, setPeople] = useState(before?.emails.join('\n') ?? ''), [hours, setHours] = useState<number | null>(24)
  const title = `Share ${a.name}`, foot = <Button onClick={close}>Close</Button>
  if (!cf || !data) return <Sheet title={title} foot={foot}><p role="status">Loading…</p></Sheet>
  if (!cf.connected || !cf.key || cf.problem) return <Sheet title={title} foot={<>{foot}<Link className={button('primary')} to="/apps/links" onClick={close}>Connect Cloudflare</Link></>}><p>A public link needs a domain at Cloudflare. {cf.connected ? 'The connection needs your attention first.' : 'Connect your account once, and you can share any app.'}</p></Sheet>
  if (!data.tunnel.program) return <Sheet title={title} foot={foot}><p>Nook needs cloudflared, Cloudflare's own program that carries visitors to this Mac. Install it in Terminal, then open this again:</p><CopyLine text="brew install cloudflared" /></Sheet>
  return (
    <FormSheet title={title} yes="Turn on link" close={close} save={async () => { await api('POST', '/links', { app: a.id, name, emails: list(people), hours }); await again(client) }}>
      <p>Only the people you list can open it. Cloudflare sends each of them a code by email first.</p>
      <Field label="Name" mono required autoFocus maxLength={63} value={name} onChange={(e) => setName(e.target.value.toLowerCase())} hint={<>The address will be <b className="font-medium [overflow-wrap:anywhere]">{name || '…'}.{cf.domain}</b></>} />
      <People value={people} set={setPeople} />
      <Span value={hours} set={setHours} hint="You can turn it off sooner, or give it more time." />
      <Notice>They can do everything in this app that you can, unless it has its own sign-in. The link works while this Mac is awake and Nook is running.</Notice>
    </FormSheet>
  )
}

function People({ value, set }: { value: string; set: (v: string) => void }) {
  return (
    <div className="space-y-1.5">
      <label htmlFor="people" className="block text-[14px] font-medium text-ink">Who can open it</label>
      <textarea id="people" required rows={4} spellCheck={false} autoCapitalize="off" aria-describedby="people-h" placeholder={'you@example.com\nfriend@example.com'} className={cn(field, 'py-2 font-mono text-[14px]')} value={value} onChange={(e) => set(e.target.value)} />
      <p id="people-h" className="text-xs text-ink-muted">One email address on each line. Add your own, so you can test it.</p>
    </div>
  )
}

function ChangePeople({ l, close }: { l: PublicLink; close: (v?: boolean) => void }) {
  const client = useQueryClient(), [people, setPeople] = useState(l.emails.join('\n'))
  return (
    <FormSheet title={`Who can open ${l.host}`} yes="Save" close={close} save={async () => { try { await api('PATCH', `/links/${l.id}`, { emails: list(people) }); toast('Saved') } finally { await again(client) } }}>
      <People value={people} set={setPeople} />
      <p className="text-[14px]">Nook doesn't write to them: send them the address yourself. If you remove someone, everybody has to sign in again.</p>
    </FormSheet>
  )
}

function ChangeTime({ l, close }: { l: PublicLink; close: (v?: boolean) => void }) {
  const client = useQueryClient(), [hours, setHours] = useState(l.hours)
  return <FormSheet title={`How long ${l.host} stays on`} yes="Save" close={close} save={async () => { await api('PATCH', `/links/${l.id}`, { hours }); toast('Saved'); await again(client) }}><Span value={hours} set={setHours} hint="The time starts again now." /></FormSheet>
}

const clock = (t: number) => new Date(t * 1000).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })
const day = (t: number) => (new Date(t * 1000).toDateString() === new Date().toDateString() ? '' : new Date(t * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) + ', ')

/** The link of one app, in whatever state it is. */
export function LinkCard({ l, tunnel, named }: { l: PublicLink; tunnel: { connected: boolean; error: string | null }; named?: boolean }) {
  const client = useQueryClient(), url = `https://${l.host}`
  const off = async () => { const out = await api<{ left: boolean }>('DELETE', `/links/${l.id}`); await again(client); if (out.left) toast("The link is off, but Nook couldn't tidy up at Cloudflare", true); else toast('The link is off') }
  const works = l.state === 'on' && tunnel.connected && !l.stopped && !l.down && !l.trouble
  return (
    <div className="space-y-3 rounded-lg border bg-surface p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">{l.state === 'on' ? <Out href={url} className="[overflow-wrap:anywhere]">{l.host}</Out> : <span className="font-medium [overflow-wrap:anywhere]">{l.host}</span>}
            {l.step ? <Badge tone="run"><Dot tone="run" pulse className="h-1.5 w-1.5" />{l.state === 'off' ? 'Turning off' : 'Turning on'}</Badge> : l.state === 'on' ? <Badge tone={works ? 'ok' : 'warn'}><Dot tone={works ? 'ok' : 'warn'} className="h-1.5 w-1.5" />{works ? 'Public link on' : l.trouble && tunnel.connected ? 'Needs a look' : 'Not reachable now'}</Badge> : <Badge tone="idle">Off</Badge>}</div>
          <Sub>{named && <span>{l.app === l.repo ? l.app : `${l.app} in ${l.repo}`}</span>}{l.state !== 'off' && <span title={l.emails.join(', ')}>{l.emails.length === 1 ? l.emails[0] : plural(l.emails.length, 'person', 'people')} can open it</span>}{l.state === 'on' && <span title={l.until ? new Date(l.until * 1000).toLocaleString() : undefined}>{l.until ? `turns off ${within(l.until)}` : 'stays on until you turn it off'}</span>}</Sub>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {l.state === 'on' && <><CopyButton text={url} label="Copy link" /><Button small look="ghost" icon={Pencil} onClick={() => open((close) => <ChangePeople l={l} close={close} />, 'max-w-lg')}>Who can open it</Button><Button small look="ghost" icon={Clock} onClick={() => open((close) => <ChangeTime l={l} close={close} />, 'max-w-md')}>Change time</Button></>}
          {(l.state === 'on' || (l.step && l.state === 'starting')) && <Act small icon={Power} act={off}>Turn off</Act>}
          {l.left && <><Act small icon={RefreshCw} act={off}>Try again</Act><Act small look="ghost" icon={X} act={async () => {
            if (!(await ask({ title: `Forget ${l.host}?`, text: `The link is off, but its address and its email check are still at Cloudflare. Nook won't remove them any more, so delete them there yourself: the DNS record ${l.host}, then the Access application “Nook: ${l.host}”.`, yes: 'Forget it', danger: true }))) return
            await api('POST', `/links/${l.id}/forget`); await again(client)
          }}>Forget it</Act></>}
          {l.state === 'off' && !l.left && !l.step && <Act small look="ghost" icon={X} act={async () => { await api('DELETE', `/links/${l.id}`); await again(client) }}>Dismiss</Act>}
        </div>
      </div>
      {l.step && <p role="status" className="flex items-center gap-2 text-[14px] text-ink-secondary"><Loader2 className="h-3.5 w-3.5 flex-shrink-0 animate-spin text-run" aria-hidden />{l.step}</p>}
      {l.state === 'on' && l.stopped && <Notice>The app is stopped. The link works again when you start it.</Notice>}
      {l.state === 'on' && !l.stopped && !tunnel.connected && <Notice>{tunnel.error ?? "This Mac isn't connected to Cloudflare right now. Nook keeps trying."}</Notice>}
      {l.state === 'on' && !l.stopped && tunnel.connected && (l.trouble ? <Notice tone="bad" role="alert">{l.trouble}</Notice> : l.down && <Notice>The app itself isn't answering, so visitors get an error after they sign in.</Notice>)}
      {l.state === 'on' && works && l.last && <p className="text-xs text-ink-muted">It couldn't be opened from {day(l.last.from)}{clock(l.last.from)} to {day(l.last.to)}{clock(l.last.to)}. {l.last.why}</p>}
      {l.error && !l.step && <Notice tone={l.left ? 'warn' : 'bad'} role="alert">{l.left && <b className="font-semibold">The link is off. </b>}{l.error}</Notice>}
    </div>
  )
}

export const AppLinkCard = (p: { app: number }) => (PHONE ? null : <OwnLink {...p} />)
function OwnLink({ app }: { app: number }) {
  const { data } = useLinks(), l = data?.links.find((x) => x.app_id === app)
  return l ? <LinkCard l={l} tunnel={data!.tunnel} /> : null
}

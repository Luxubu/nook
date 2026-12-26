// Public links: which apps are shared, and the connection to Cloudflare that this needs.
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CircleCheck, CircleX, Globe, RefreshCw, TriangleAlert, Unplug } from 'lucide-react'
import { api, type Cloudflare, type Domain, q, says } from '../lib/api'
import { useTitle } from '../components/Layout'
import { LinkCard, useLinks } from '../components/Share'
import { Act, ask, Button, button, Card, Choice, Field, H2, Head, Loading, Mono, Notice, Page, Problem, Row, Sub, toast, When } from '../components/ui'

// Opens Cloudflare's own page with the permissions filled in. It leaves out any name it doesn't know, so they are listed here too.
const RIGHTS = [
  ['argotunnel', 'edit', 'Account', 'Cloudflare Tunnel', 'Edit'], ['access', 'edit', 'Account', 'Access: Apps and Policies', 'Edit'],
  ['access_acct', 'edit', 'Account', 'Access: Organizations, Identity Providers, and Groups', 'Edit'], ['dns', 'edit', 'Zone', 'DNS', 'Edit'], ['zone', 'read', 'Zone', 'Zone', 'Read'],
]
const TOKENS = 'https://dash.cloudflare.com/profile/api-tokens'
const MAKE = `${TOKENS}?permissionGroupKeys=${encodeURIComponent(JSON.stringify(RIGHTS.map(([key, type]) => ({ key, type }))))}&accountId=*&zoneId=all&name=Nook`

export default function LinksPage() {
  useTitle('Public links')
  const client = useQueryClient(), { data: c, error } = useQuery(q.cloudflare()), { data: links } = useLinks()
  const set = (now: Cloudflare) => client.setQueryData(q.cloudflare().queryKey, now)
  if (!c) return <Page>{error ? <Problem error={error} /> : <Loading />}</Page>
  return (
    <Page className="max-w-4xl">
      <Head title="Public links" />
      <p className="max-w-2xl text-ink-muted">Give an app on this Mac an address on the internet that only the people you choose can open. Cloudflare checks their email before they get in.</p>
      {links && links.links.length > 0 ? <div className="space-y-3"><H2>Shared apps</H2>{links.links.map((l) => <LinkCard key={l.id} l={l} tunnel={links.tunnel} named />)}</div>
        : c.connected && c.key && !c.problem && <Card className="px-5 py-4 text-ink-secondary">Nothing is shared. Open an app on the <Link className="link font-medium" to="/apps">Apps page</Link> and click <b className="font-medium">Share</b>.</Card>}
      <H2>Your Cloudflare account</H2>
      {c.connected && <Connected c={c} set={set} />}
      {(!c.connected || !c.key || !!c.problem) && <Connect again={c.connected} set={set} />}
    </Page>
  )
}

function Connect({ again, set }: { again: boolean; set: (c: Cloudflare) => void }) {
  const [key, setKey] = useState(''), [domains, setDomains] = useState<Domain[]>([]), [zone, setZone] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const accounts = new Set(domains.map((d) => d.account)).size
  const save = async (e: React.FormEvent) => {
    e.preventDefault()
    if (busy) return
    setError('')
    if (domains.length && !zone) return setError('Choose a domain.')
    setBusy(true)
    try {
      const out = await api<Cloudflare | { choose: Domain[] }>('PUT', '/cloudflare', { key, zone })
      if ('choose' in out) setDomains(out.choose)
      else { set(out); toast('Cloudflare is connected') }
    } catch (x) { setError(says(x)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5 sm:p-6">
      <form className="space-y-5" onSubmit={save}>
        <div className="space-y-1"><h2 className="text-base font-semibold">{again ? 'Give Nook a new key' : 'Connect Cloudflare'}</h2>
          <p className="text-ink-muted">Connecting puts nothing online. You need a domain on Cloudflare, and Zero Trust set up in that account. Zero Trust has a free plan.</p></div>
        <div className="space-y-2">
          <h3 className="text-[13px] font-medium">1. Make a key for Nook</h3>
          <p className="text-ink-secondary">Cloudflare calls it an API token. Its page opens with the permissions filled in: check them, choose only the account and the domain you want to use, and create the token.</p>
          <a className={button('outline')} href={MAKE} target="_blank" rel="noopener"><Globe className="h-3.5 w-3.5" aria-hidden />Make a key at Cloudflare</a>
          <details className="text-[13px]"><summary className="w-fit cursor-pointer rounded font-medium text-ink-secondary hover:text-ink">The permissions it needs</summary>
            <ul className="mt-2 space-y-1 text-ink-secondary">{RIGHTS.map(([id, , where, what, how]) => <li key={id}>{where} · {what} · <b className="font-medium">{how}</b></li>)}</ul></details>
        </div>
        <div className="space-y-2">
          <h3 className="text-[13px] font-medium">2. Give it to Nook</h3>
          <Field label="Cloudflare key" type="password" autoComplete="off" mono required value={key} onChange={(e) => { setKey(e.target.value); setDomains([]); setZone('') }} hint="It's kept in this Mac's Keychain, not in Nook's own data or its backups." />
        </div>
        {domains.length > 0 && <fieldset className="space-y-2"><legend className="mb-1.5 text-[13px] font-medium">Which domain should your apps use?</legend>
          {domains.map((d) => <Choice key={d.id} name="zone" value={d.id} now={zone} set={setZone} title={d.name} text={accounts > 1 ? d.account : `Such as recipe-box.${d.name}`} />)}</fieldset>}
        {error && <Notice tone="bad" role="alert">{error}</Notice>}
        <Button type="submit" look="primary" aria-busy={busy || undefined}>{busy ? 'Asking Cloudflare…' : 'Connect'}</Button>
      </form>
    </Card>
  )
}

function Connected({ c, set }: { c: Cloudflare; set: (c: Cloudflare) => void }) {
  const left = c.expires ? (Date.parse(c.expires) - Date.now()) / 86_400_000 : null, bad = !c.key || !!c.problem
  const off = async () => {
    if (!(await ask({ title: 'Disconnect Cloudflare?', text: "Nook removes the key from this Mac's Keychain. The key still exists at Cloudflare until you delete it there.", yes: 'Disconnect' }))) return
    await api('DELETE', '/cloudflare'); set({ connected: false }); toast('Cloudflare is disconnected')
  }
  return (
    <Card>
      <div className="flex flex-wrap items-start gap-3 p-5">
        {bad ? <TriangleAlert className="mt-0.5 h-5 w-5 flex-shrink-0 text-warn" aria-hidden /> : <CircleCheck className="mt-0.5 h-5 w-5 flex-shrink-0 text-ok" aria-hidden />}
        <div className="min-w-0 flex-1 space-y-1">
          <h2 className="font-semibold [overflow-wrap:anywhere]">{bad ? 'Cloudflare needs your attention' : `Connected to ${c.domain}`}</h2>
          <Sub>{bad && <span>{c.domain}</span>}<span>{c.account}</span>{c.team && <Mono className="[overflow-wrap:anywhere]">{c.team}</Mono>}<span>checked <When t={c.checked} /></span></Sub>
        </div>
        <div className="flex flex-wrap gap-2">
          {c.key && <Act small icon={RefreshCw} act={async () => { const now = await api<Cloudflare>('POST', '/cloudflare/check'); set(now); if (now.key && !now.problem) toast('Everything still works') }}>Check again</Act>}
          <Act small look="ghost" icon={Unplug} act={off}>Disconnect</Act>
        </div>
      </div>
      {!c.key ? <div className="px-5 pb-5"><Notice>The key isn't in this Mac's Keychain. That's normal after restoring a backup on another Mac. Give Nook a new one below.</Notice></div> : <>
        {c.problem && <div className="px-5 pb-5"><Notice role="alert">{c.problem} <a className="link font-medium" href={TOKENS} target="_blank" rel="noopener">Your keys at Cloudflare</a></Notice></div>}
        {!c.problem && left !== null && left < 14 && <div className="px-5 pb-5"><Notice>{left > 0 ? `This key stops working on ${new Date(c.expires!).toLocaleDateString(undefined, { dateStyle: 'long' })}.` : 'This key has expired.'} Before then, disconnect and connect again with a new one.</Notice></div>}
        {!!c.checks?.length && <><ul className="border-t" aria-label="What the key can see">{c.checks.map((x) => (
          <Row key={x.id} className="py-2.5">{x.ok ? <CircleCheck className="h-4 w-4 flex-shrink-0 text-ok" aria-hidden /> : <CircleX className="h-4 w-4 flex-shrink-0 text-bad" aria-hidden />}<div className="min-w-0 flex-1"><span className="font-medium">{x.name}</span><Sub><span>{x.needs}</span></Sub></div><span className="text-[13px] text-ink-muted">{x.ok ? 'Nook can see these' : x.off ? 'Not set up' : 'Not allowed'}</span></Row>
        ))}</ul>
        <p className="border-t px-5 py-3 text-[13px] text-ink-muted">Nook only checked that it can see these. If the key may not change them, Nook tells you when you share an app.</p></>}
      </>}
    </Card>
  )
}

// Nook on your phone: what to do on this Mac, and what the phone shows before it is let in.
import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Smartphone } from 'lucide-react'
import { api, q, says } from '../lib/api'
import { useTitle } from '../components/Layout'
import { Act, ask, Button, Card, CopyLine, field, H2, Head, Loading, Notice, Out, Page, Problem, Row, Sub, toast, When } from '../components/ui'

const GUIDE = 'https://github.com/Luxubu/nook/blob/main/docs/guide.md#a-real-iphone-app'
const spaced = (code: string) => `${code.slice(0, 4)} ${code.slice(4)}`

export default function PhonePage() {
  useTitle('Phone')
  const client = useQueryClient(), { data: d, error } = useQuery({ ...q.phone(), refetchInterval: 4000 })
  const [code, setCode] = useState<{ code: string; until: number; had: number } | null>(null)
  useEffect(() => { if (!code) return; const t = setTimeout(() => setCode(null), code.until * 1000 - Date.now()); return () => clearTimeout(t) }, [code])
  if (!d) return <Page>{error ? <Problem error={error} /> : <Loading />}</Page>
  const last = d.phones.at(-1)?.id ?? 0, used = !!code && last > code.had, live = !used && code
  return (
    <Page className="max-w-3xl">
      <Head title="Phone" />
      <p className="text-ink-muted">See your repos, runs and apps on your phone. It can only read: it can't change, start or delete anything. This Mac has to be awake.</p>
      {d.public && <Notice tone="bad" role="alert">Tailscale Funnel is on for this address, which puts it on the internet. Nook refuses those visitors, but turn it off: <code className="font-mono">tailscale funnel reset</code></Notice>}
      <Card className="space-y-4 p-5">
        <H2>Connect a phone</H2>
        {!d.tailscale ? <p className="text-ink-secondary">Nook uses Tailscale to reach your phone without going on the public internet. Install it on this Mac and sign in. This page updates by itself.</p>
          : !d.address ? <><p className="text-ink-secondary">Run this once in Terminal. It gives Nook an address that only devices in your Tailscale account can reach.</p><CopyLine text={`tailscale serve --bg ${d.port}`} /></>
          : <ol className="list-decimal space-y-4 pl-5 text-ink-secondary">
              <li>Install Tailscale on your phone and sign in with the same account.</li>
              <li className="space-y-3"><p>Choose how to open Nook on your phone.</p>
                <section aria-labelledby="web" className="space-y-2 rounded-lg border p-4"><h3 id="web" className="font-medium text-ink">Web version</h3>
                  <p>Open this address in Safari. Tap Share, then Add to Home Screen, and open Nook from there.</p><CopyLine text={d.address} /></section>
                <section aria-labelledby="app" className="space-y-2 rounded-lg border p-4"><h3 id="app" className="font-medium text-ink">iPhone app</h3>
                  <p>Open the Nook app and unlock it with Face ID.</p>
                  <p>Not installed yet? You build it on this Mac with Xcode and an Apple developer account. <Out href={GUIDE}>See how</Out> The guide asks for this line:</p><CopyLine text={`NOOK_ADDRESS = ${new URL(d.address).host}`} /></section></li>
              <li className="space-y-2"><p>Enter a code from here. The web version and the app each need their own.</p>
                {live && <p className="font-mono text-3xl font-semibold tracking-wider text-ink" role="status" aria-label="Code">{spaced(code.code)}</p>}
                {live && <p className="text-[14px] text-ink-muted">It works once, for 10 minutes.</p>}
                {used && <Notice tone="ok" role="status">Your phone is connected.</Notice>}
                <Act look={live ? 'outline' : 'primary'} act={async () => setCode({ ...(await api<{ code: string; until: number }>('POST', '/phone/code')), had: last })}>{live ? 'Make a new code' : 'Make a code'}</Act></li>
            </ol>}
      </Card>
      {d.phones.length > 0 && <div className="space-y-3"><H2>Connected</H2><Card><ul>{d.phones.map((p) => (
        <Row key={p.id}><Smartphone className="h-4 w-4 flex-shrink-0 text-ink-muted" aria-hidden /><div className="min-w-0 flex-1"><span className="font-medium">{p.name}</span><Sub><span>connected <When t={p.created} /></span><span>last used <When t={p.seen} /></span></Sub></div>
          <Act small aria-label={`Remove ${p.name}`} act={async () => {
            if (!(await ask({ title: `Remove this ${p.name}?`, text: 'It can no longer open Nook, until you connect it again.', yes: 'Remove', danger: true }))) return
            await api('DELETE', `/phone/${p.id}`); await client.invalidateQueries({ queryKey: ['phone'] }); toast('Removed')
          }}>Remove</Act></Row>
      ))}</ul></Card></div>}
    </Page>
  )
}

/** All that a phone sees before it is let in. */
export function Pair() {
  const [code, setCode] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center gap-6 px-6 py-10">
      <div className="space-y-3 text-center"><img src="/static/icon.svg" alt="" width="56" height="56" className="mx-auto" /><h1 className="text-xl font-semibold">Connect to Nook</h1><p className="text-ink-muted">On your Mac, open Nook, choose Phone and make a code.{!/NookApp/.test(navigator.userAgent) && ' For the full screen, add this page to your home screen first and enter the code there.'}</p></div>
      <form className="space-y-3" onSubmit={async (e) => {
        e.preventDefault(); if (busy) return
        setBusy(true); setError('')
        try { await api('POST', '/phone/pair', { code }); location.reload() } catch (x) { setError(says(x)); setBusy(false) }
      }}>
        <input aria-label="Code" inputMode="numeric" autoComplete="one-time-code" placeholder="0000 0000" required maxLength={12} value={code} onChange={(e) => setCode(e.target.value)} className={`${field} h-12 text-center font-mono !text-2xl tracking-wider`} />
        <Button type="submit" look="primary" className="h-11 w-full" aria-busy={busy || undefined}>Connect</Button>
        {error && <Notice tone="bad" role="alert">{error}</Notice>}
      </form>
    </main>
  )
}

import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { KeyRound, RotateCcw, Trash2 } from 'lucide-react'
import { api, ApiError, type Backup, enc, q, type Repo } from '../lib/api'
import { cn } from '../lib/format'
import { useTitle } from '../components/Layout'
import { Mark, Sha } from '../components/status'
import { Act, ask, Button, Card, Field, field, Loading, Mono, Notice, Problem, Row, Sub, Switch, toast, When } from '../components/ui'
import { useRepo } from './Repo'

const PARTS = [['general', 'General'], ['secrets', 'Secrets'], ['backup', 'GitHub backup'], ['mac', 'Mac jobs'], ['buttons', 'App buttons'], ['delete', 'Delete repo']] as const
function Part({ id, title, text, children }: { id: string; title: string; text?: React.ReactNode; children: React.ReactNode }) {
  return <Card id={id} className="scroll-mt-28 space-y-4 p-5 lg:scroll-mt-16 sm:p-6"><div className="space-y-1"><h2 className="font-semibold">{title}</h2>{text && <p className="text-ink-muted">{text}</p>}</div>{children}</Card>
}
const List = ({ children }: { children: React.ReactNode }) => <ul className="overflow-hidden rounded-lg border">{children}</ul>

export default function Settings() { const r = useRepo(); return <Parts key={r.name} r={r} /> }
function Parts({ r }: { r: Repo }) {
  const go = useNavigate(), client = useQueryClient(), { hash, key: visit } = useLocation(), url = `/repos/${enc(r.name)}`
  useTitle(`Settings · ${r.name}`)
  const secrets = useQuery(q.secrets(r.name)), backup = useQuery({ ...q.backup(r.name), refetchInterval: 1500 }), own = useQuery(q.buttons(r.name))
  const ready = !!secrets.data && !!backup.data && !!own.data, error = secrets.error ?? backup.error ?? own.error
  useEffect(() => { if (ready && hash) document.getElementById(hash.slice(1))?.scrollIntoView() }, [ready, hash, visit])
  const [description, setDescription] = useState(r.description), [branch, setBranch] = useState(r.default_branch), [key, setKey] = useState(''), [value, setValue] = useState('')
  const again = () => client.invalidateQueries({ predicate: (x) => x.queryKey[1] === r.name || ['overview', 'watch'].includes(String(x.queryKey[0])) })
  const patch = async (data: Record<string, unknown>, said: string) => { await api('PATCH', url, data); await again(); toast(said) }
  if (!ready) return error ? <Problem error={error} /> : <Loading />
  const run = (f: () => Promise<unknown>) => (e: React.FormEvent) => { e.preventDefault(); f().catch((x) => toast(x.message, true)) }
  return (
    <div className="gap-8 lg:grid lg:grid-cols-[10rem_minmax(0,48rem)]">
      <nav aria-label="Settings" className="sticky top-12 z-10 -mx-4 flex gap-1 self-start overflow-x-auto border-b bg-surface-subtle px-4 py-2 sm:-mx-6 sm:px-6 lg:top-16 lg:mx-0 lg:flex-col lg:border-0 lg:bg-transparent lg:p-0">
        {PARTS.map(([id, t]) => <Link key={id} to={{ hash: id }} replace className="whitespace-nowrap rounded-lg px-2.5 py-1.5 text-[13px] font-medium text-ink-muted transition-colors hover:bg-surface-muted hover:text-ink">{t}</Link>)}
      </nav>
      <div className="mt-5 space-y-5 lg:mt-0">
      <Part id="general" title="General">
        <form className="space-y-4" onSubmit={run(() => patch({ description, ...(r.empty ? {} : { default_branch: branch }) }, 'Saved'))}>
          <Field label="Description" maxLength={300} value={description} onChange={(e) => setDescription(e.target.value)} />
          {!r.empty && <div className="space-y-1.5"><label htmlFor="branch" className="block text-[13px] font-medium">Default branch</label><select id="branch" value={branch} onChange={(e) => setBranch(e.target.value)} className={cn(field, 'h-9 max-w-xs')}>{r.branches.map((b) => <option key={b.name}>{b.name}</option>)}</select></div>}
          <Button type="submit">Save</Button>
        </form>
      </Part>
      <Part id="secrets" title="Secrets" text={<>Passwords and tokens your pipelines need. Use them as <Mono className="text-ink">{'${{ secrets.NAME }}'}</Mono>. They are hidden in logs and can't be read back here.</>}>
        {secrets.data!.items.length > 0 && <List>{secrets.data!.items.map((x) => (
          <Row key={x.name}><KeyRound className="h-4 w-4 text-ink-muted" aria-hidden /><div className="min-w-0 flex-1"><Mono className="font-medium">{x.name}</Mono><Sub><span>Updated <When t={x.updated} /></span></Sub></div>
            <Act small look="ghost" icon={Trash2} aria-label={`Delete ${x.name}`} act={async () => { if (await ask({ title: `Delete ${x.name}?`, text: 'Pipelines that use this secret will fail until you add it again.', yes: 'Delete secret', danger: true })) { await api('DELETE', `${url}/secrets/${enc(x.name)}`); await again(); toast('Secret deleted') } }}>Delete</Act></Row>
        ))}</List>}
        <form className="grid items-start gap-3 sm:grid-cols-[14rem_1fr]" onSubmit={run(async () => { await api('PUT', `${url}/secrets`, { name: key.trim(), value }); setKey(''); setValue(''); await again(); toast('Secret saved') })}>
          <Field label="Name" mono required placeholder="API_TOKEN" value={key} onChange={(e) => setKey(e.target.value)} />
          <div className="space-y-1.5"><label htmlFor="value" className="block text-[13px] font-medium">Value</label><textarea id="value" required rows={1} autoComplete="off" spellCheck={false} value={value} onChange={(e) => setValue(e.target.value)} className={cn(field, 'min-h-9 resize-y py-2 font-mono text-[13px]')} /></div>
          <Button type="submit" className="justify-self-start">Save secret</Button>
        </form>
      </Part>
      <Part id="backup" title="GitHub backup" text={backup.data!.backup ? undefined : 'Copies your default branch to a repo on GitHub after every push, so your code also exists outside this Mac. It only sends code out and never overwrites anything on GitHub.'}>
        {backup.data!.backup ? <BackupOn r={r} b={backup.data!.backup} again={again} /> : <BackupOff r={r} again={again} />}
      </Part>
      <Part id="mac" title="Mac jobs">
        <Switch on={r.allow_mac} title="Allow Mac jobs" set={async (v) => { if (!v || (await ask({ title: 'Allow Mac jobs?', text: `Anything pushed to ${r.name} will be able to run commands on this Mac as you. Only allow this for code you trust.`, yes: 'Allow' }))) await patch({ allow_mac: v }, v ? 'Mac jobs are allowed' : 'Mac jobs are off') }}>Lets this repo's pipelines run commands directly on this Mac, with full access to your files. Leave it off for code you don't fully trust. Docker jobs work either way.</Switch>
      </Part>
      <Part id="buttons" title="App buttons" text={<>A repo can add its own buttons to the Apps page, in the file <Mono>.nook/apps.yml</Mono>.</>}>
        {own.data!.error && <Notice tone="bad">{own.data!.error}</Notice>}
        {Object.entries(own.data!.apps).map(([app, a]) => [app, [...(a.start ? [{ name: 'Start', run: a.start }] : []), ...(a.stop ? [{ name: 'Stop', run: a.stop }] : []), ...(a.program?.run ? [{ name: 'Start', run: a.program.run }] : []), ...a.buttons]] as const).filter(([, x]) => x.length).map(([app, x]) => <List key={app}>{x.map((x) => <Row key={x.name}><div className="min-w-0"><span className="font-medium">{x.name}</span> <span className="text-[13px] text-ink-muted">for {app}</span><pre className="mt-1 whitespace-pre-wrap font-mono text-xs text-ink-secondary [overflow-wrap:anywhere]">{x.run.trim()}</pre></div></Row>)}</List>)}
        <Switch on={r.allow_buttons} title="Allow app buttons" set={async (v) => { if (!v || (await ask({ title: 'Allow app buttons?', text: `Buttons that ${r.name}'s code describes will be able to run commands on this Mac as you, when you click them. Only allow this for code you trust.`, yes: 'Allow' }))) await patch({ allow_buttons: v }, v ? 'App buttons are allowed' : 'App buttons are off') }}>Lets these buttons run commands on this Mac, with full access to your files. A program you start runs in the folder where you work on this repo. They run only when you click one, and always as the newest version of {r.default_branch || 'the default branch'} has them.</Switch>
      </Part>
      <Part id="delete" title="Delete repo" text="Stops its apps and removes its runs, secrets and logs. The code itself moves to Nook's trash folder.">
        <Act look="danger" icon={Trash2} act={async () => {
          if (!(await ask({ title: `Delete ${r.name}?`, text: "Its apps stop, and its runs, secrets and logs are removed for good. The code moves to Nook's trash folder.", yes: 'Delete repo', danger: true, type: r.name }))) return
          await api('DELETE', url); toast('Repo deleted'); go('/')
          client.removeQueries({ predicate: (x) => x.queryKey[1] === r.name }); client.invalidateQueries()
        }}>Delete {r.name}</Act>
      </Part>
      </div>
    </div>
  )
}

function BackupOff({ r, again }: { r: Repo; again: () => Promise<unknown> }) {
  const [url, setUrl] = useState(''), put = (more = {}) => api('PUT', `/repos/${enc(r.name)}/backup`, { url: url.trim(), ...more })
  const [busy, setBusy] = useState(false)
  return (
    <form className="space-y-4" onSubmit={async (e) => {
      e.preventDefault()
      if (busy) return
      setBusy(true)
      try {
        try { await put() } catch (x) {
          if (!(x instanceof ApiError) || x.status !== 409) throw x
          if (!(await ask({ title: 'Back up to a public repo?', text: `Anyone on the internet can read ${url.trim()}. Backing up there publishes ${r.name}'s code and its history.`, yes: 'Back up publicly', danger: true }))) return
          await put({ public_ok: true })
        }
        await again()
      } catch (x) { toast((x as Error).message, true) } finally { setBusy(false) }
    }}>
      <Field label="GitHub address" mono required placeholder={`https://github.com/you/${r.name}.git`} value={url} onChange={(e) => setUrl(e.target.value)} hint="Use a repo that already exists on GitHub. If GitHub Actions is on there, each backup can start a run, so turn it off to avoid using minutes." />
      <Button type="submit" aria-busy={busy || undefined}>Turn on backup</Button>
    </form>
  )
}
function BackupOn({ r, b, again }: { r: Repo; b: Backup; again: () => Promise<unknown> }) {
  const url = `/repos/${enc(r.name)}/backup`, web = b.url.startsWith('https://') && b.url.replace(/\.git$/, '')
  const [s, text] = b.status === 'running' ? (['running', 'Backing up…'] as const) : b.status === 'failed' ? (['failed', "The last backup didn't work"] as const)
    : b.behind || !b.sha ? (['queued', b.auto || !b.sha ? 'Waiting to back up' : "New commits aren't backed up yet"] as const) : (['success', `${b.target} is backed up`] as const)
  return (
    <>
      <List><Row><Mark s={s} label={text} /><div className="min-w-0 flex-1"><span className="font-medium">{text}</span><Sub>{web ? <a className="quiet" href={web} target="_blank" rel="noopener">{web.slice(8)}</a> : <span>{b.url}</span>}{b.saved && <span>Last copied <When t={b.saved} /></span>}{b.saved && b.sha && <Sha repo={r.name} sha={b.sha} />}</Sub></div>
        <Act small icon={RotateCcw} disabled={b.status === 'running'} act={async () => { await api('POST', url); await again(); toast('Backing up') }}>Back up now</Act></Row></List>
      {b.status === 'failed' && <Notice tone="bad">{b.error}</Notice>}
      <Switch on={b.auto} title="Back up after every push" set={async (v) => { await api('PATCH', url, { auto: v }); await again(); toast(v ? 'Nook will back up every push' : 'Automatic backup is off') }}>Sends only {b.target}. If GitHub can't be reached, Nook tries again every 15 minutes.</Switch>
      <p className="text-[13px] text-ink-muted">Secrets, runs and app data aren't included. <Act small look="ghost" className="h-auto p-0 text-[13px] text-link underline" act={async () => { if (await ask({ title: 'Stop backing up to GitHub?', text: "New commits will exist only on this Mac. What's already on GitHub stays there.", yes: 'Stop backup' })) { await api('DELETE', url); await again(); toast('Backup is off') } }}>Stop using this backup</Act></p>
    </>
  )
}

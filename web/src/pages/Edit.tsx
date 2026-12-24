// Writing a file in the browser. Pipelines get starters and are checked as you type.
import { useEffect, useRef, useState } from 'react'
import { Link, useBlocker, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, enc, q, says, shaOf, type Starter } from '../lib/api'
import { at } from '../lib/links'
import { cn } from '../lib/format'
import { useTitle } from '../components/Layout'
import { Graph } from '../components/status'
import { ask, Button, button, Card, Choice, Field, field, Loading, Notice, Problem, toast } from '../components/ui'
import { useRepo } from './Repo'

const FLOW = '.nook/workflows/'
export default function Edit() { return <Editing key={useLocation().search} /> }

function Editing() {
  const r = useRepo(), [query] = useSearchParams(), isNew = !!query.get('new'), given = query.get('path') ?? '', ref = query.get('ref') || r.default_branch
  const flow = !!query.get('pipeline') || given.startsWith(FLOW)
  // The commit being edited stays the one this page was opened at, so a push in the meantime is noticed when saving.
  const [sha] = useState(() => shaOf(r, ref))
  const file = useQuery({ ...q.file(r.name, sha, given), enabled: !isNew }), flows = useQuery({ ...q.pipelines(r.name), enabled: isNew && flow })
  const title = isNew ? (flow ? 'New pipeline' : 'New file') : 'Edit file'
  useTitle(`${title} · ${r.name}`)
  const error = file.error ?? flows.error
  if (error) return <Problem error={error} />
  if (!isNew) {
    if (!file.data) return <Loading />
    if (!file.data.editable) return <Problem error={new Error("This file can't be edited in the browser.")} />
    return <Form {...{ title, flow, isNew, ref_: ref }} path={given} text={file.data.text!} expect={file.data.sha} picks={[]} />
  }
  if (!flow) return <Form {...{ title, flow, isNew, ref_: ref }} path={given} text="" expect={r.empty ? undefined : sha} picks={[]} />
  if (!flows.data) return <Loading />
  const used = flows.data.items.map((i) => i.file)
  let name = 'pipeline.yml'
  for (let k = 2; used.includes(name); k++) name = `pipeline-${k}.yml`
  return <Form {...{ title, flow, isNew, ref_: ref }} path={given || FLOW + name} text={flows.data.suggestions[0].yaml} expect={r.empty ? undefined : sha} picks={flows.data.suggestions} />
}

type Check = { ok: true; warnings: string[]; jobs: { key: string; name: string; needs: string[] }[] } | { ok: false; error: string }
function Form(start: { title: string; flow: boolean; isNew: boolean; ref_: string; path: string; text: string; expect?: string; picks: Starter[] }) {
  // Kept from when the page opened: fresh data arriving must not replace what is being written.
  const [{ title, flow, isNew, ref_: ref, path: oldPath, expect, picks }] = useState(start)
  const r = useRepo(), go = useNavigate(), client = useQueryClient(), save = useRef<HTMLButtonElement>(null)
  const [path, setPath] = useState(oldPath), [text, setText] = useState(start.text), [clean, setClean] = useState(start.text), [pick, setPick] = useState('0')
  const [message, setMessage] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false), [check, setCheck] = useState<Check | null>(null)
  const saved = useRef(false), free = useRef(false), dirty = text !== clean

  const leave = useBlocker(({ currentLocation: a, nextLocation: b }) => dirty && !saved.current && (a.pathname !== b.pathname || a.search !== b.search))
  useEffect(() => {
    if (leave.state === 'blocked') ask({ title: 'Leave without saving?', text: 'Your changes to this file will be lost.', yes: 'Leave', danger: true }).then((yes) => (yes ? leave.proceed() : leave.reset()))
  }, [leave.state]) // eslint-disable-line
  useEffect(() => {
    if (!dirty) return
    const stay = (e: BeforeUnloadEvent) => { if (!saved.current) e.preventDefault() }
    addEventListener('beforeunload', stay)
    return () => removeEventListener('beforeunload', stay)
  }, [dirty])
  useEffect(() => {
    if (!flow) return
    let on = true
    const t = setTimeout(() => api<Check>('POST', '/validate', { text }).then((c) => on && setCheck(c), () => {}), check ? 300 : 0)
    return () => { on = false; clearTimeout(t) }
  }, [text, flow]) // eslint-disable-line

  const submit = async () => {
    if (busy) return
    setBusy(true); setError('')
    try {
      const out = await api<{ runs: number[] }>('POST', `/repos/${enc(r.name)}/files`, { path, old_path: isNew ? null : oldPath, content: text, branch: ref, message, new: isNew, expect })
      saved.current = true
      await client.invalidateQueries({ queryKey: ['repo', r.name] })
      toast(out.runs.length ? 'Saved. Your pipeline is running.' : 'Saved')
      go(out.runs.length ? `/run/${out.runs[0]}` : flow ? at(r.name, '/pipelines') : at(r.name, '/file', { ref: ref === r.default_branch ? null : ref, path }))
    } catch (e) { setError(says(e)); setBusy(false) }
  }
  return (
    <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); submit() }}>
      <h2 className="text-base font-semibold">{title}</h2>
      {picks.length > 0 && <fieldset><legend className="mb-2 text-[13px] font-medium">Start from</legend><div className="grid gap-2.5 md:grid-cols-3">{picks.map((s, i) => (
        <Choice key={s.id} name="pick" value={String(i)} now={pick} title={s.title} text={s.text} extra={s.match && <span className="mt-1 block text-xs font-medium text-ok">Fits this repo</span>} set={async (v) => {
          if (dirty && !(await ask({ title: 'Replace your changes?', text: 'What you wrote will be replaced with this starter.', yes: 'Replace' }))) return
          setPick(v); setText(picks[+v].yaml); setClean(picks[+v].yaml)
        }} />
      ))}</div></fieldset>}
      <Field label="File name" mono required value={path} onChange={(e) => setPath(e.target.value)} className="max-w-xl" />
      <div className="space-y-1.5">
        <label htmlFor="text" className="block text-[13px] font-medium">Content</label>
        <textarea id="text" value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} autoCapitalize="off" aria-describedby="hint" wrap="off" className={cn(field, 'h-[52vh] min-h-64 resize-y py-3 font-mono text-[13px] leading-6')}
          onBlur={() => { free.current = false }}
          onKeyDown={(e) => {
            if (e.key === 'Escape') free.current = true
            else if (e.key === 'Tab' && !free.current && !e.shiftKey) { e.preventDefault(); document.execCommand('insertText', false, '  ') }
            else if (e.key === 's' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); save.current?.click() }
          }} />
        <p id="hint" className="text-xs text-ink-muted">Tab indents. Press Esc, then Tab, to leave the editor. ⌘S saves.</p>
      </div>
      {flow && <div aria-live="polite" className="space-y-2">{check && (check.ok ? <><Graph jobs={check.jobs} />{check.warnings.map((w) => <Notice key={w}>{w}</Notice>)}</> : <Notice tone="bad">{check.error}</Notice>)}</div>}
      <Card className="sticky bottom-3 z-10 flex flex-wrap items-center gap-3 p-3">
        <input aria-label="What changed?" value={message} onChange={(e) => setMessage(e.target.value)} placeholder="What changed? (optional)" maxLength={300} autoComplete="off" className={cn(field, 'h-8 min-w-48 flex-1')} />
        <span className="text-[13px] text-ink-muted">Saves to {ref}</span>
        <Link className={button('ghost')} to={flow ? at(r.name, '/pipelines') : at(r.name, isNew ? '' : '/file', { ref: ref === r.default_branch ? null : ref, path: isNew ? '' : oldPath })}>Cancel</Link>
        <Button ref={save} type="submit" look="primary" aria-busy={busy || undefined}>Save</Button>
        {error && <Notice tone="bad" role="alert" className="w-full">{error}</Notice>}
      </Card>
    </form>
  )
}

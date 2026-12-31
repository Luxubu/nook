// The basic pieces: buttons, cards, fields, dialogs, messages.
import { forwardRef, useEffect, useId, useRef, useState, useSyncExternalStore } from 'react'
import { Check, Copy, Ellipsis, ExternalLink, Loader2, X, type LucideIcon } from 'lucide-react'
import { says } from '../lib/api'
import { ago, cn } from '../lib/format'
import { PHONE } from '../lib/phone'

// ---------- small shared state ----------
export function store<T>(value: T) {
  const subs = new Set<() => void>()
  return {
    get: () => value,
    set: (v: T) => { value = v; subs.forEach((f) => f()) },
    use: () => useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f) }, () => value),
  }
}

// ---------- buttons ----------
type Look = 'primary' | 'outline' | 'ghost' | 'danger'
const button = (look: Look, small?: boolean) => cn(
  'inline-flex flex-shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg font-medium transition-colors duration-100 active:translate-y-px',
  'disabled:pointer-events-none disabled:opacity-45 aria-busy:pointer-events-none aria-busy:opacity-60',
  small ? 'h-7 px-2.5 text-xs' : 'h-8 px-3 text-[14px]',
  look === 'primary' && 'bg-brand-600 text-white shadow-sm hover:bg-brand-700',
  look === 'outline' && 'border border-border-strong/80 bg-surface text-ink-secondary hover:bg-surface-muted hover:text-ink',
  look === 'ghost' && 'text-ink-secondary hover:bg-surface-muted hover:text-ink',
  look === 'danger' && 'border border-bad/40 bg-surface text-bad hover:bg-bad-soft',
)
interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> { look?: Look; small?: boolean; icon?: LucideIcon }
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(({ look = 'outline', small, icon: Icon, className, children, type = 'button', ...p }, ref) => (
  <button ref={ref} type={type} className={cn(button(look, small), className)} {...p}>{Icon && <Icon className="h-3.5 w-3.5" aria-hidden />}{children}</button>
))
Button.displayName = 'Button'
export { button }

/** A button that does something on the server: busy while it works, and says so if it fails. A phone only reads, so it has none. */
export const Act = (p: ActProps) => (PHONE ? null : <Doer {...p} />)
type ActProps = Omit<ButtonProps, 'onClick'> & { act: () => Promise<unknown> }
function Doer({ act, icon: Icon, children, ...p }: ActProps) {
  const [busy, setBusy] = useState(false)
  const here = useRef(true)
  useEffect(() => { here.current = true; return () => { here.current = false } }, [])
  return (
    <Button {...p} aria-busy={busy || undefined} icon={busy ? undefined : Icon} onClick={async () => {
      if (busy) return
      setBusy(true)
      try { await act() } catch (e) { toast(says(e), true) } finally { if (here.current) setBusy(false) }
    }}>{busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}{children}</Button>
  )
}

// ---------- a small menu ----------
export interface MenuItem { label: string; icon?: LucideIcon; act: () => unknown }
/** What isn't needed often. In the browser's top layer, so nothing around it can cut it off. */
export function More({ label, items }: { label: string; items: MenuItem[] }) {
  const id = useId(), button = useRef<HTMLButtonElement>(null), box = useRef<HTMLDivElement>(null), [on, setOn] = useState(false)
  useEffect(() => { // React 18 doesn't know about popovers, so their event is listened to here
    const me = box.current!, toggled = (e: Event) => {
      const open = (e as ToggleEvent).newState === 'open'
      setOn(open)
      if (!open) return
      const at = button.current!.getBoundingClientRect(), h = me.offsetHeight
      me.style.left = `${Math.max(8, Math.min(at.left, innerWidth - me.offsetWidth - 8))}px`
      me.style.top = `${at.bottom + 4 + h > innerHeight && at.top > h + 8 ? at.top - h - 4 : at.bottom + 4}px`
      all()[0]?.focus({ preventScroll: true })
    }
    me.addEventListener('toggle', toggled)
    return () => me.removeEventListener('toggle', toggled)
  }, [])
  useEffect(() => {
    if (!on) return
    const hide = () => box.current?.hidePopover()
    window.addEventListener('scroll', hide, { passive: true }); window.addEventListener('resize', hide)
    return () => { window.removeEventListener('scroll', hide); window.removeEventListener('resize', hide) }
  }, [on])
  const all = () => [...box.current!.querySelectorAll<HTMLElement>('[role=menuitem]')]
  return (
    <>
      <Button ref={button} small look="ghost" className="px-1.5" aria-label={label} title={label} aria-haspopup="menu" aria-expanded={on} {...{ popovertarget: id }}><Ellipsis className="h-4 w-4" aria-hidden /></Button>
      <div ref={box} id={id} {...{ popover: 'auto' }} className="fixed inset-auto m-0 w-60 rounded-xl border bg-surface p-1 text-ink shadow-modal"
        onKeyDown={(e) => {
          const list = all(), i = list.indexOf(document.activeElement as HTMLElement), to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: -1 }[e.key]
          if (e.key === 'Tab') return box.current!.hidePopover()
          if (to === undefined) return
          e.preventDefault(); list.at(to % list.length)?.focus()
        }}>
        <div role="menu" aria-label={label}>{items.map(({ label: t, icon: Icon, act }) => (
          <button key={t} type="button" role="menuitem" tabIndex={-1} className="flex h-8 w-full items-center gap-2.5 rounded-lg px-2.5 text-left text-[14px] font-medium text-ink-secondary hover:bg-surface-muted hover:text-ink focus:bg-surface-muted focus:text-ink focus-visible:ring-0"
            onClick={async () => { box.current!.hidePopover(); try { await act() } catch (e) { toast(says(e), true) } }}>{Icon && <Icon className="h-3.5 w-3.5 flex-shrink-0" aria-hidden />}{t}</button>
        ))}</div>
      </div>
    </>
  )
}

// ---------- layout ----------
export const Card = ({ className, ...p }: React.HTMLAttributes<HTMLElement>) => <section className={cn('overflow-hidden rounded-xl border bg-surface shadow-card', className)} {...p} />
export const Row = ({ className, ...p }: React.HTMLAttributes<HTMLLIElement>) => <li className={cn('flex items-center gap-3 px-4 py-3 [&:not(:first-child)]:border-t', className)} {...p} />
export const Sub = ({ className, ...p }: React.HTMLAttributes<HTMLDivElement>) => <div className={cn('flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[14px] text-ink-muted [&>*:not(:first-child)]:before:mr-1.5 [&>*:not(:first-child)]:before:text-ink-muted/60 [&>*:not(:first-child)]:before:content-["·"]', className)} {...p} />
export const Page = ({ className, ...p }: React.HTMLAttributes<HTMLDivElement>) => <div className={cn('mx-auto w-full max-w-6xl space-y-6 px-4 py-6 sm:px-6 lg:px-8', className)} {...p} />
export function Head({ title, children }: { title: React.ReactNode; children?: React.ReactNode }) {
  return <div className="flex flex-wrap items-center justify-between gap-3"><h1 className="text-xl font-semibold tracking-tight">{title}</h1><div className="flex flex-wrap items-center gap-2">{children}</div></div>
}
export const H2 = ({ className, ...p }: React.HTMLAttributes<HTMLHeadingElement>) => <h2 className={cn('text-sm font-semibold text-ink', className)} {...p} />
export function Empty({ title, children, icon: Icon }: { title: string; children?: React.ReactNode; icon?: LucideIcon }) {
  return (
    <Card className="flex flex-col items-center gap-3 border-dashed px-6 py-14 text-center shadow-none">
      {Icon && <span className="grid h-10 w-10 place-items-center rounded-xl bg-run-soft text-run"><Icon className="h-5 w-5" aria-hidden /></span>}
      <h2 className="text-base font-semibold">{title}</h2>
      <div className="flex max-w-md flex-col items-center gap-3 text-ink-muted">{children}</div>
    </Card>
  )
}
export type Tone = 'ok' | 'bad' | 'warn' | 'run' | 'idle'
export const SOFT: Record<Tone, string> = { ok: 'bg-ok-soft text-ok', bad: 'bg-bad-soft text-bad', warn: 'bg-warn-soft text-warn', run: 'bg-run-soft text-run', idle: 'bg-surface-muted text-ink-secondary' }
export const DOT: Record<Tone, string> = { ok: 'bg-emerald-500', bad: 'bg-red-500', warn: 'bg-amber-500', run: 'bg-brand-400', idle: 'bg-slate-400' }
export const Badge = ({ tone, className, ...p }: React.HTMLAttributes<HTMLSpanElement> & { tone: Tone }) => <span className={cn('inline-flex flex-shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium', SOFT[tone], className)} {...p} />
export const Dot = ({ tone, pulse, className, title }: { tone: Tone; pulse?: boolean; className?: string; title?: string }) => <span title={title} className={cn('inline-block h-2 w-2 flex-shrink-0 rounded-full', DOT[tone], pulse && 'animate-pulse', className)} />
export const Notice = ({ tone = 'warn', className, ...p }: React.HTMLAttributes<HTMLDivElement> & { tone?: Tone }) => <div className={cn('rounded-lg px-3.5 py-2.5 text-[14px] leading-5 [overflow-wrap:anywhere]', SOFT[tone], className)} {...p} />
export const Mono = ({ className, ...p }: React.HTMLAttributes<HTMLElement>) => <code className={cn('font-mono text-[0.92em]', className)} {...p} />

// ---------- waiting and problems ----------
export function useLate(on: boolean, ms = 150) {
  const [late, setLate] = useState(false)
  useEffect(() => { if (!on) return setLate(false); const t = setTimeout(() => setLate(true), ms); return () => clearTimeout(t) }, [on, ms])
  return on && late
}
/** Grey shapes, but only if the wait is long enough to notice. */
export function Loading({ rows = 6 }: { rows?: number }) {
  if (!useLate(true)) return <div className="min-h-[60vh]" aria-busy />
  return <Card className="animate-pulse" aria-busy aria-label="Loading">{Array.from({ length: rows }, (_, i) => <div key={i} className="flex gap-4 border-t px-4 py-3.5 first:border-0"><div className="h-3 w-1/4 rounded bg-surface-muted" /><div className="h-3 w-1/2 rounded bg-surface-muted" /></div>)}</Card>
}
export function Problem({ error }: { error: unknown }) {
  const lost = (error as { status?: number })?.status === 404
  return <Empty title={lost ? 'Not found' : "This page didn't load"}><p>{says(error)}</p><Button onClick={() => location.reload()}>Try again</Button></Empty>
}

// ---------- time ----------
const beat = store(0)
setInterval(() => beat.set(beat.get() + 1), 20_000)
export function When({ t }: { t: number | null | undefined }) {
  beat.use()
  return t ? <time dateTime={new Date(t * 1000).toISOString()} title={new Date(t * 1000).toLocaleString()} className="whitespace-nowrap">{ago(t)}</time> : null
}

// ---------- fields ----------
export const field = 'w-full rounded-lg border border-border-strong bg-surface px-3 text-sm text-ink placeholder:text-ink-muted/70 transition-shadow focus:border-brand-400 focus:outline-none focus:ring-2 focus:ring-brand-400/40'
interface FieldProps { label: React.ReactNode; hint?: React.ReactNode; optional?: boolean; className?: string }
export function Field({ label, hint, optional, className, mono, ...p }: FieldProps & { mono?: boolean } & Omit<React.InputHTMLAttributes<HTMLInputElement>, 'className'>) {
  const id = useId()
  return (
    <div className={cn('space-y-1.5', className)}>
      <label htmlFor={id} className="block text-[14px] font-medium text-ink">{label}{optional && <span className="font-normal text-ink-muted"> (optional)</span>}</label>
      <input id={id} autoComplete="off" aria-describedby={hint ? id + 'h' : undefined} className={cn(field, 'h-9', mono && 'font-mono text-[14px]')} spellCheck={!mono} {...p} />
      {hint && <p id={id + 'h'} className="text-xs text-ink-muted">{hint}</p>}
    </div>
  )
}
export function Choice({ name, value, now, set, title, text, extra }: { name: string; value: string; now: string; set: (v: string) => void; title: string; text: string; extra?: React.ReactNode }) {
  return (
    <label className={cn('flex cursor-pointer gap-3 rounded-lg border bg-surface p-3.5 transition-colors hover:border-brand-400', now === value && 'border-brand-500 ring-1 ring-brand-500')}>
      <input type="radio" name={name} value={value} checked={now === value} onChange={() => set(value)} className="mt-0.5 h-4 w-4 accent-brand-600" />
      <span><span className="block font-medium">{title}</span><span className="block text-[14px] text-ink-muted">{text}</span>{extra}</span>
    </label>
  )
}
/** Resolves to false, or throws, if the change should not happen. */
export function Switch({ on, set, title, children }: { on: boolean; set: (v: boolean) => Promise<unknown>; title: string; children: React.ReactNode }) {
  const [busy, setBusy] = useState<boolean | null>(null)
  const id = useId(), now = busy ?? on
  return (
    <div className="flex items-start gap-3">
      <button type="button" role="switch" aria-checked={now} aria-labelledby={id} aria-describedby={id + 'd'} className={cn('relative mt-0.5 h-5 w-9 flex-shrink-0 rounded-full transition-colors', now ? 'bg-brand-600' : 'bg-slate-400 dark:bg-slate-600')}
        onClick={async () => { if (busy !== null) return; setBusy(!on); try { await set(!on) } catch (e) { toast(says(e), true) } finally { setBusy(null) } }}>
        <span className={cn('absolute left-0.5 top-0.5 h-4 w-4 rounded-full bg-white shadow transition-transform', now && 'translate-x-4')} />
      </button>
      <div><div id={id} className="font-medium">{title}</div><div id={id + 'd'} className="text-[14px] text-ink-muted">{children}</div></div>
    </div>
  )
}
export function CopyLine({ text }: { text: string }) {
  return <div className="flex items-center gap-2 rounded-lg border bg-surface-subtle py-1.5 pl-3 pr-1.5"><code className="min-w-0 flex-1 overflow-x-auto whitespace-nowrap py-1 font-mono text-[13px]">{text}</code><CopyButton text={text} /></div>
}
export const copy = (text: string) => navigator.clipboard.writeText(text).then(() => toast('Copied'), () => toast("Your browser didn't allow copying.", true))
export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [done, setDone] = useState(false)
  useEffect(() => { if (!done) return; const t = setTimeout(() => setDone(false), 1600); return () => clearTimeout(t) }, [done])
  return <Button small look="ghost" icon={done ? Check : Copy} onClick={() => navigator.clipboard.writeText(text).then(() => setDone(true), () => toast("Your browser didn't allow copying.", true))}><span aria-live="polite">{done ? 'Copied' : label}</span></Button>
}
/** A link to another site. This Mac's own addresses mean something else on a phone, so there they are only text. */
export const Out = ({ href, children, className }: { href: string; children: React.ReactNode; className?: string }) => PHONE && /^https?:\/\/(localhost|127\.0\.0\.1)\b/.test(href) ? <span className={className}>{children}</span> : <a href={href} target="_blank" rel="noopener" className={cn('link inline-flex items-center gap-1 font-medium', className)}>{children}<ExternalLink className="h-3 w-3" aria-hidden /></a>

// ---------- messages ----------
const toasts = store<{ id: number; text: string; bad: boolean }[]>([])
let next = 1
export function toast(text: string, bad = false) {
  const id = next++
  toasts.set([...toasts.get().slice(-3), { id, text, bad }])
  setTimeout(() => drop(id), bad ? 8000 : 3200)
}
const drop = (id: number) => toasts.set(toasts.get().filter((t) => t.id !== id))
export function Toasts() {
  return (
    <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-80 max-w-[calc(100vw-2rem)] flex-col gap-2" role="status" aria-live="polite">
      {toasts.use().map((t) => (
        <div key={t.id} className={cn('pointer-events-auto flex animate-rise items-start gap-2 rounded-lg border bg-surface px-3.5 py-3 text-[14px] font-medium shadow-modal', t.bad && 'border-bad/40 text-bad')}>
          <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{t.text}</span><button aria-label="Close message" className="rounded text-ink-muted hover:text-ink" onClick={() => drop(t.id)}><X className="h-4 w-4" /></button>
        </div>
      ))}
    </div>
  )
}

// ---------- dialogs ----------
interface Open { id: number; body: (close: (v?: unknown) => void) => React.ReactNode; className?: string; done: (v: unknown) => void }
const dialogs = store<Open[]>([])
/** Opens a dialog and waits for what it closes with (undefined if it was dismissed). */
export const open = <T,>(body: Open['body'], className?: string) => new Promise<T | undefined>((done) => dialogs.set([...dialogs.get(), { id: next++, body, className, done: done as Open['done'] }]))
export const anyOpen = () => dialogs.get().length > 0
export const Dialogs = () => <>{dialogs.use().map((d) => <Dialog key={d.id} d={d} />)}</>
function Dialog({ d }: { d: Open }) {
  const ref = useRef<HTMLDialogElement>(null), value = useRef<unknown>(undefined)
  useEffect(() => { if (!ref.current?.open) ref.current?.showModal() }, [])
  const close = (v?: unknown) => { value.current = v; ref.current?.close() }
  return (
    <dialog ref={ref} className={cn('m-auto max-h-[88vh] w-[calc(100vw-2rem)] max-w-md animate-pop overflow-hidden rounded-2xl border bg-surface p-0 text-ink shadow-modal', d.className)}
      onMouseDown={(e) => { if (e.target === e.currentTarget) close() }}
      onClose={(e) => { if (e.target !== e.currentTarget) return; dialogs.set(dialogs.get().filter((x) => x !== d)); d.done(value.current) }}>
      {d.body(close)}
    </dialog>
  )
}
export function Sheet({ title, children, foot }: { title: React.ReactNode; children: React.ReactNode; foot: React.ReactNode }) {
  return <div className="flex max-h-[88vh] flex-col"><h2 className="px-6 pb-2 pt-5 text-base font-semibold [overflow-wrap:anywhere]">{title}</h2><div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 pb-5 pt-1 text-ink-secondary">{children}</div><div className="flex flex-wrap justify-end gap-2 border-t bg-surface-subtle px-6 py-3">{foot}</div></div>
}
interface Question { title: string; text: string; yes: string; danger?: boolean; type?: string }
export const ask = (o: Question) => open<boolean>((close) => <Ask {...o} close={close} />).then(Boolean)
function Ask({ title, text, yes, danger, type, close }: Question & { close: (v?: boolean) => void }) {
  const [typed, setTyped] = useState('')
  const ok = !type || typed === type
  return (
    <form onSubmit={(e) => { e.preventDefault(); if (ok) close(true) }}>
      <Sheet title={title} foot={<><Button onClick={() => close()}>Cancel</Button><Button type="submit" look={danger ? 'danger' : 'primary'} disabled={!ok} autoFocus={!type && !danger}>{yes}</Button></>}>
        <p>{text}</p>
        {type && <Field label={<>Type <b>{type}</b> to confirm</>} mono value={typed} onChange={(e) => setTyped(e.target.value)} autoFocus />}
      </Sheet>
    </form>
  )
}
/** A form in a dialog. Stays open, and says why, if saving fails. */
export function FormSheet({ title, yes, children, save, close }: { title: string; yes: string; children: React.ReactNode; save: () => Promise<unknown>; close: (v?: boolean) => void }) {
  const [error, setError] = useState(''), [busy, setBusy] = useState(false)
  return (
    <form onSubmit={async (e) => { e.preventDefault(); if (busy) return; setBusy(true); setError(''); try { await save(); close(true) } catch (x) { setError(says(x)); setBusy(false) } }}>
      <Sheet title={title} foot={<><Button onClick={() => close()}>Cancel</Button><Button type="submit" look="primary" aria-busy={busy || undefined}>{yes}</Button></>}>{children}{error && <Notice tone="bad" role="alert">{error}</Notice>}</Sheet>
    </form>
  )
}

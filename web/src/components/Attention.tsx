// The top of the home page: what needs you, each with the button that takes you there.
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { CheckCircle2, CircleAlert, TriangleAlert } from 'lucide-react'
import { api, q } from '../lib/api'
import { cn } from '../lib/format'
import { OpenDocker } from './OpenDocker'
import { Act, button, Card, H2, Mono, Row } from './ui'

export function Attention() {
  const { data: d } = useQuery({ ...q.attention(), refetchInterval: 5000 })
  if (!d) return <div className="h-5" aria-hidden />
  if (!d.items.length) return <p role="status" className="flex h-5 items-center gap-2 text-[14px] text-ink-muted">{d.ready ? <><CheckCircle2 className="h-4 w-4 text-ok" aria-hidden /><span><b className="font-medium text-ink">All good.</b> Tests, apps and backups need nothing from you.</span></> : 'Looking at your apps…'}</p>
  return (
    <section aria-labelledby="attention" className="space-y-3">
      <H2 id="attention">Needs attention</H2>
      <Card><ul>{d.items.map((i) => {
        const Icon = i.tone === 'bad' ? CircleAlert : TriangleAlert
        return (
          <Row key={i.key} className="py-2.5">
            <Icon className={cn('h-4 w-4 flex-shrink-0', i.tone === 'bad' ? 'text-bad' : 'text-warn')} aria-hidden />
            <div className="min-w-0 flex-1"><p className="font-medium [overflow-wrap:anywhere]">{i.text}</p>{(i.note || i.shown) && <p className="text-[14px] text-ink-muted [overflow-wrap:anywhere]">{i.note}{i.note && i.shown && ' · '}{i.shown && <Mono>{i.shown}</Mono>}</p>}</div>
            {i.key === 'docker' ? <div className="text-[14px] text-ink-muted"><OpenDocker /></div> : i.folder ? <Act small aria-label={`${i.action}: ${i.text}`} act={() => api('POST', '/folders/open', { path: i.folder, in: 'finder' })}>{i.action}</Act>
              : <Link className={button('outline', true)} to={i.to!} aria-label={`${i.action}: ${i.text}`}>{i.action}</Link>}
          </Row>
        )
      })}</ul></Card>
    </section>
  )
}

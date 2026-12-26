import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, q, says } from '../lib/api'
import { at } from '../lib/links'
import { useTitle } from '../components/Layout'
import { OpenDocker } from '../components/OpenDocker'
import { Button, Card, Choice, Field, Head, Notice, Page } from '../components/ui'

const EXAMPLE = 'hello-nook'
export default function NewRepo() {
  useTitle('New repo')
  const asked = useSearchParams()[0].get('start') ?? '', go = useNavigate(), client = useQueryClient()
  const [start, setStart] = useState(['example', 'import'].includes(asked) ? asked : 'empty')
  const [url, setUrl] = useState(''), [typed, setTyped] = useState<string | null>(null), [description, setDescription] = useState('')
  const [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const guess = start === 'example' ? EXAMPLE : start === 'import' ? (url.trim().replace(/\/+$/, '').split(/[/:]/).pop() || '').replace(/\.git$/, '').replace(/[^\w.-]+/g, '-') : ''
  const name = typed ?? guess
  const { data: health } = useQuery({ ...q.status(), refetchInterval: (s) => (s.state.data?.docker === false ? 2000 : 5000) })
  const blocked = start === 'example' && health?.docker === false
  return (
    <Page className="max-w-2xl">
      <Head title="New repo" />
      <Card className="p-6">
        <form className="space-y-5" onSubmit={async (e) => {
          e.preventDefault()
          if (busy || blocked) return
          setBusy(true); setError('')
          try {
            const r = await api<{ name: string }>('POST', '/repos', { name, description, start, url })
            await client.invalidateQueries({ queryKey: ['overview'] })
            go(at(r.name))
          } catch (x) { setError(says(x)); setBusy(false); client.invalidateQueries({ queryKey: q.status().queryKey }) }
        }}>
          <fieldset className="grid gap-2.5"><legend className="mb-2 text-[13px] font-medium">Start with</legend>
            <Choice name="start" value="empty" now={start} set={setStart} title="Nothing" text="Push your own code to it" />
            <Choice name="start" value="import" now={start} set={setStart} title="An existing repo" text="Copy it from GitHub or from a folder on this Mac" />
            <Choice name="start" value="example" now={start} set={setStart} title="The example site" text="See tests and publishing work from start to finish" />
          </fieldset>
          {start === 'import' && <Field label="Address to copy from" mono required placeholder="https://github.com/you/project.git" value={url} onChange={(e) => setUrl(e.target.value)} hint="Copied once, with its full history. Nook never sends anything back." />}
          <Field label="Name" required maxLength={64} spellCheck={false} value={name} onChange={(e) => setTyped(e.target.value)} />
          <Field label="Description" optional maxLength={300} value={description} onChange={(e) => setDescription(e.target.value)} />
          {blocked && <Notice className="flex flex-wrap items-center justify-between gap-3"><p className="min-w-0 flex-1 basis-64">The example runs its test in Docker, which isn't running. Open Docker, and you can create it here.</p><OpenDocker /></Notice>}
          {error && !blocked && <Notice tone="bad" role="alert">{error}</Notice>}
          <Button type="submit" look="primary" disabled={blocked} aria-busy={busy || undefined}>Create repo</Button>
        </form>
      </Card>
    </Page>
  )
}

// Opens Docker Desktop. What shows it is there only while Docker is off, so it goes away by itself.
import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, q } from '../lib/api'
import { Act } from './ui'

export function OpenDocker({ className }: { className?: string }) {
  const client = useQueryClient()
  const [opening, setOpening] = useState(false)
  // It may never start, for example when it waits for an answer in its own window: then offer the button again.
  useEffect(() => { if (!opening) return; const t = setTimeout(() => setOpening(false), 90_000); return () => clearTimeout(t) }, [opening])
  if (opening) return <p role="status">Opening Docker. This can take a minute…</p>
  return <Act small className={className} act={async () => { await api('POST', '/docker/open'); setOpening(true); client.invalidateQueries({ queryKey: q.status().queryKey }) }}>Open Docker</Act>
}

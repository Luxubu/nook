// Opens Docker Desktop. What shows it is there only while Docker is off, so it goes away by itself.
import { useEffect, useLayoutEffect } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, q } from '../lib/api'
import { Act, store } from './ui'

const asked = store(0) // when Docker was last told to open: kept while moving between pages
const onPage = store(0) // how many messages about Docker the page itself shows
/** The side menu only speaks up about Docker when the page doesn't. */
export const usePageSaysIt = () => onPage.use() > 0

export function OpenDocker({ menu }: { menu?: boolean }) {
  const client = useQueryClient(), { data: health } = useQuery(q.status()), at = asked.use()
  useLayoutEffect(() => { if (menu) return; onPage.set(onPage.get() + 1); return () => onPage.set(onPage.get() - 1) }, [menu])
  useEffect(() => { if (health?.docker) asked.set(0) }, [health?.docker])
  // It may never start, for example when it waits for an answer in its own window: then offer the button again.
  useEffect(() => { if (!at) return; const t = setTimeout(() => asked.set(0), at + 90_000 - Date.now()); return () => clearTimeout(t) }, [at])
  if (health?.docker) return <p role="status">Docker is open. One moment…</p>
  if (at) return <p role="status">Opening Docker. This can take a minute…</p>
  return <Act small act={async () => { await api('POST', '/docker/open'); asked.set(Date.now()); client.invalidateQueries({ queryKey: q.status().queryKey }) }}>Open Docker</Act>
}

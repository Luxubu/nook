// Everything that is asked of Nook's server.
import { queryOptions, type QueryClient } from '@tanstack/react-query'
import { PHONE } from './phone'

export type RunStatus = 'queued' | 'running' | 'success' | 'failed' | 'cancelled' | 'skipped'
export interface JobBrief { id: number; key: string; name: string; status: RunStatus; started: number | null; finished: number | null }
export interface Run {
  id: number; number: number; file: string; name: string; event: 'push' | 'manual' | 'schedule' | 'rerun'; branch: string; sha: string; message: string
  status: RunStatus; error: string | null; created: number; started: number | null; finished: number | null; repo: string; jobs?: JobBrief[]
}
export interface Step { id: number; name: string; status: RunStatus; started: number | null; finished: number | null }
export interface Tests { passed: number; failed: number; skipped: number; names: string[] }
export interface Job extends JobBrief { needs: string[]; where: string; port: number | null; steps: Step[]; tests?: Tests | null; broke?: string | null }
export interface RunFull extends Run { jobs: Job[] }
export type AppStatus = 'running' | 'deploying' | 'stopped' | 'crashed' | 'failed' | 'new'
export interface AppBrief { id: number; name: string; type: 'docker' | 'static' | 'process'; port: number; status: AppStatus; desired: string; note: string | null; release_id: number | null; repo: string; seen?: WatchState | null }
export interface Release { id: number; run_id: number; number: number; sha: string; message: string; status: 'ready' | 'failed' | 'building' | 'removed'; error: string | null; created: number }
export interface AppFull extends AppBrief { releases: Release[] }
export interface Commit { sha: string; author: string; time: number; subject: string; body: string }
export interface Branch { name: string; sha: string; time: number; subject: string }
export interface BranchInfo extends Branch { ahead: number; behind: number; tests: Verdict }
export type Verdict = 'success' | 'failed' | 'running' | null
export interface Review {
  branch: string; sha: string; into: string; into_sha: string; base: string | null; ahead: number; behind: number; state: 'ready' | 'conflicts' | 'merged' | 'unrelated'; conflicts: string[]
  commits: (Commit & { run: { id: number; status: RunStatus } | null })[]; runs: Run[]; tests: Verdict; expected: boolean; together: boolean; starts: string[]; deploys: string[]
}
export interface Backup { url: string; auto: boolean; status: string; error: string | null; sha: string | null; saved: number | null; behind: boolean; target: string }
export interface RepoBrief { id: number; name: string; description: string; status: 'ready' | 'importing' | 'failed'; runs: Run[]; tests: RunStatus | null; pipelines: number; apps: AppBrief[]; commit?: Commit | null }
export interface Repo {
  name: string; description: string; status: 'ready' | 'importing' | 'failed'; error: string | null; clone_url: string; allow_mac: boolean; allow_buttons: boolean
  branches: Branch[]; tags: Branch[]; default_branch: string; empty: boolean; commits: number; apps: AppBrief[]; runs: Run[]; tests: RunStatus | null; backup: Backup | null
}
export interface TreeItem { name: string; type: 'tree' | 'blob' | 'commit'; size: number | null; change?: { sha: string; time: number; subject: string } }
export interface Tree { items: TreeItem[]; sha: string; commit: Commit; readme: { name: string; html: string | null; text: string | null } | null }
export interface FileData { path: string; sha: string; size: number; kind: 'text' | 'image' | 'binary' | 'large'; commit: Commit | null; lines?: string[]; text?: string; editable?: boolean; html?: string; image?: boolean }
export type DiffLine = [string, number | null, number | null, string]
export interface DiffFile { path: string; old: string | null; status: string; adds: number; dels: number; lines: DiffLine[]; binary: boolean; cut: boolean }
export interface Pipeline { file: string; name: string; error: string | null; warnings: string[]; on: { push?: { branches: string[]; paths?: string[] }; schedule?: string[] }; jobs: string[]; mac: boolean }
export interface Starter { id: string; title: string; text: string; yaml: string; match: boolean }
export type WatchState = 'up' | 'down' | 'updating' | 'stopped' | 'unknown'
export interface Watched {
  key: string; kind: 'nook' | 'docker' | 'background' | 'site'; name: string; original: string; state: WatchState; note: string | null; since: number | null; link: string | null
  alert: boolean; hidden: boolean; mem: number | null; cpu: number | null; ms?: number | null; repo?: string; url?: string; ports?: number[]
  parts?: { name: string; container: string; state: WatchState }[]
  about?: string | null; folder?: string; seen?: number | null // of a background program: when it last did something
  busy: string | null; result: { ok: boolean; text: string; at: number; output: boolean } | null; ask?: string[] | null
  buttons: { repo: string; sha: string; name: string; confirm: string | null }[]; locked: { repo: string; names: string[]; own: boolean }[]
}
export interface Program {
  key: string; kind: 'program' | 'open'; name: string; repo: string; sha: string; about: string | null; folder: string; path: string | null; port: number | null
  state: 'up' | 'stopped' | 'elsewhere'; since: number | null; locked: boolean; busy: string | null; result: Watched['result']
}
export interface Watch { items: Watched[]; programs: Program[]; docker: boolean | null; disk: { free_gb: number; used_pct: number; low: boolean } | null; alerts: boolean; ready: boolean; events: { id: number; at: number; name: string; state: 'up' | 'down' | 'stopped'; note: string | null }[] }
export interface Overview { repos: RepoBrief[]; runs: Run[]; apps: AppBrief[] }
export interface Need { key: string; tone: 'bad' | 'warn'; text: string; note: string | null; action: string; to?: string; folder?: string; shown?: string }
export interface Paged { more: boolean; page: number }
export interface OwnButtons { apps: Record<string, { start: string | null; stop: string | null; buttons: { name: string; run: string; confirm: string | null }[]; program: { kind: 'background' | 'program' | 'open'; run?: string } | null }>; error: string | null }

export interface LocalFolder { path: string; shown: string; remote: string; direct: boolean; to: string | null; branch: string | null; changed: number | null; ahead: number | null; behind: number | null; new_branch: boolean }
export interface LocalFolders { folders: LocalFolder[]; others: { path: string; shown: string; to: string | null }[]; place: string | null; roots: string[]; cut: boolean; editor: string | null; editors: string[] }

export interface BackupResult { file?: string; size?: number; repos?: number; databases?: string[]; volumes?: number; problems?: string[]; repo?: string; secrets?: number; database?: string; kept?: string[] }
interface BackupDetail { repos: number; databases: string[]; volumes: number; problems: string[] }
export interface Full {
  folder: string | null; auto: boolean; every: number; keep: number; password: boolean; away: boolean; drive: string | null; same_disk: boolean; repos: number
  drives: { name: string; path: string; free: number; writable: boolean }[]; files: { path: string; name: string; size: number; at: number; status: string | null; detail: BackupDetail | null }[]
  databases: { name: string; image: string | null; running: boolean; postgres: boolean; on: boolean }[] | null
  last: { at: number; status: 'ok' | 'partial' | 'failed'; error: string | null; detail: Partial<BackupDetail> } | null; good: number | null; late: boolean
  job: { kind: 'backup' | 'restore'; busy: boolean; text: string; done: number; error: string | null; result: BackupResult | null } | null
  restored: { made: number; at: number; aside: string; problems: string[]; kept: string[] } | null
}
export interface Cloudflare {
  connected: boolean; key?: boolean; domain?: string; account?: string; team?: string | null; problem?: string | null; expires?: string | null; checked?: number
  checks?: { id: string; name: string; ok: boolean; off: boolean; needs: string }[]
}
export interface PublicLink {
  id: number; app_id: number; app: string; repo: string; host: string; emails: string[]; state: 'starting' | 'on' | 'off'; error: string | null
  step: string | null; left: boolean; stopped: boolean; created: number // step: what Nook is doing with it now; left: off, but something of it is still at Cloudflare
  hours: number | null; until: number | null; down: boolean // until: when it turns itself off; down: the app itself doesn't answer
  trouble: string | null; since: number | null; last: { from: number; to: number; why: string } | null // last: when it last couldn't be opened
}
export interface PublicLinks { tunnel: { program: boolean; connected: boolean; error: string | null }; links: PublicLink[] }
export interface Phones { port: number; tailscale: boolean; address: string | null; public: boolean; phones: { id: number; name: string; created: number; seen: number }[] }
export interface Domain { id: string; name: string; account: string }
export interface BackupContents {
  token: string; file: string; made: number; mac: string; problems: string[]; empty: boolean
  repos: { name: string; branches: number; tags: number; size: number; here: boolean }[]; databases: { name: string; size: number; databases: string[] }[]; volumes: { app: string; repo: string }[]
}

export class ApiError extends Error {
  constructor(message: string, readonly status = 0) { super(message) }
  get offline() { return this.status === 0 }
}

export async function api<T = unknown>(method: string, path: string, data?: unknown): Promise<T> {
  let res: Response
  try {
    res = await fetch('/api' + path, {
      method,
      headers: { 'X-Nook': '1', ...(data ? { 'Content-Type': 'application/json' } : {}) },
      body: data ? JSON.stringify(data) : undefined,
    })
  } catch {
    throw new ApiError(PHONE ? "Your phone can't reach Nook. Check that your Mac is awake and that Tailscale is on." : "Nook isn't running. Start it again with ./nook install, and this page will reconnect.")
  }
  if (PHONE && res.status === 401) location.reload() // removed on the Mac: ask for a code again
  const out = await res.json().catch(() => null)
  if (!res.ok) throw new ApiError(out?.error || "That didn't work. Try again.", res.status)
  if (out === null) throw new ApiError("Nook's answer was cut off. Try again.") // it stopped halfway through
  return out as T
}
export const get = <T>(path: string) => api<T>('GET', path)
export const enc = encodeURIComponent
export const says = (e: unknown) => (e instanceof Error ? e.message : String(e))

export function qs(o: Record<string, string | number | null | undefined | false>) {
  const s = new URLSearchParams(Object.entries(o).filter(([, v]) => v != null && v !== '' && v !== false).map(([k, v]) => [k, String(v)])).toString()
  return s ? '?' + s : ''
}

// What a commit holds never changes, so it is asked for once and then shown at once every time.
const lasts = (sha: string) => (/^[0-9a-f]{40}$/.test(sha) ? Infinity : 2000)
// While the next version of the same page loads, keep showing the last one.
const same = (...at: number[]) => <T,>(old: T | undefined, query?: { queryKey: readonly unknown[] }) => (key: readonly unknown[]) =>
  query && at.every((i) => query.queryKey[i] === key[i]) ? old : undefined

const base = (repo: string) => `/repos/${enc(repo)}`
export const q = {
  overview: () => queryOptions({ queryKey: ['overview'], queryFn: () => get<Overview>('/overview') }),
  attention: () => queryOptions({ queryKey: ['attention'], queryFn: () => get<{ items: Need[]; ready: boolean }>('/attention') }),
  cloudflare: () => queryOptions({ queryKey: ['cloudflare'], queryFn: () => get<Cloudflare>('/cloudflare') }),
  links: () => queryOptions({ queryKey: ['links'], queryFn: () => get<PublicLinks>('/links') }),
  status: () => queryOptions({ queryKey: ['status'], queryFn: () => get<{ docker: boolean; free_gb: number; down: number; backup: string | null }>('/status') }),
  repo: (repo: string) => queryOptions({ queryKey: ['repo', repo], queryFn: () => get<Repo>(base(repo)) }),
  tree: (repo: string, sha: string, path: string) => {
    const queryKey = ['tree', repo, sha, path] as const
    return queryOptions({ queryKey, queryFn: () => get<Tree>(`${base(repo)}/tree${qs({ ref: sha, path })}`), staleTime: lasts(sha), placeholderData: (old: Tree | undefined, p) => same(1, 3)(old, p)(queryKey) })
  },
  file: (repo: string, sha: string, path: string) => {
    const queryKey = ['file', repo, sha, path] as const
    return queryOptions({ queryKey, queryFn: () => get<FileData>(`${base(repo)}/file${qs({ ref: sha, path })}`), staleTime: lasts(sha), placeholderData: (old: FileData | undefined, p) => same(1, 3)(old, p)(queryKey) })
  },
  commits: (repo: string, sha: string, path: string, page: string) => {
    const queryKey = ['commits', repo, sha, path, page] as const
    return queryOptions({
      queryKey, queryFn: () => get<Paged & { commits: (Commit & { run: { id: number; status: RunStatus } | null })[] }>(`${base(repo)}/commits${qs({ ref: sha, path, page })}`),
      placeholderData: (old, p) => same(1, 3, 4)(old, p)(queryKey),
    })
  },
  commit: (repo: string, sha: string) => queryOptions({ queryKey: ['commit', repo, sha], queryFn: () => get<Commit & { files: DiffFile[]; runs: Run[] }>(`${base(repo)}/commit/${enc(sha)}`) }),
  branches: (repo: string) => queryOptions({ queryKey: ['branches', repo], queryFn: () => get<{ into: string; items: BranchInfo[] }>(`${base(repo)}/branches`) }),
  review: (repo: string, branch: string) => queryOptions({ queryKey: ['review', repo, branch], queryFn: () => get<Review>(`${base(repo)}/review${qs({ branch })}`) }),
  changes: (repo: string, from: string, to: string) => queryOptions({ queryKey: ['changes', repo, from, to], queryFn: () => get<{ files: DiffFile[] }>(`${base(repo)}/changes${qs({ from, to })}`), staleTime: Infinity }),
  pipelines: (repo: string) => queryOptions({ queryKey: ['pipelines', repo], queryFn: () => get<{ items: Pipeline[]; branch: string; suggestions: Starter[] }>(`${base(repo)}/pipelines`) }),
  secrets: (repo: string) => queryOptions({ queryKey: ['secrets', repo], queryFn: () => get<{ items: { name: string; updated: number }[] }>(`${base(repo)}/secrets`) }),
  backup: (repo: string) => queryOptions({ queryKey: ['backup', repo], queryFn: () => get<{ backup: Backup | null }>(`${base(repo)}/backup`) }),
  buttons: (repo: string) => queryOptions({ queryKey: ['buttons', repo], queryFn: () => get<OwnButtons>(`${base(repo)}/buttons`) }),
  folders: (repo: string) => queryOptions({ queryKey: ['folders', repo], queryFn: () => get<LocalFolders>(`${base(repo)}/folders`) }),
  runs: (repo: string, page: string) => queryOptions({ queryKey: ['runs', repo, page], queryFn: () => get<Paged & { runs: Run[] }>(`/runs${qs({ repo, page })}`) }),
  run: (id: string) => queryOptions({ queryKey: ['run', id], queryFn: () => get<RunFull>(`/runs/${enc(id)}`) }),
  apps: (repo: string) => queryOptions({ queryKey: ['apps', repo], queryFn: () => get<{ apps: AppFull[] }>(`/apps${qs({ repo })}`) }),
  phone: () => queryOptions({ queryKey: ['phone'], queryFn: () => get<Phones>('/phone') }),
  full: () => queryOptions({ queryKey: ['full'], queryFn: () => get<Full>('/full') }),
  watch: () => queryOptions({ queryKey: ['watch'], queryFn: async () => Object.assign({ programs: [] as Program[] }, await get<Watch>('/watch')) }),
}

/** The commit a branch or tag points at now. Anything else (a commit id) is passed on as it is. */
export function shaOf(r: Repo, ref: string | null | undefined) {
  const hit = ref ? [...r.tags, ...r.branches].find((b) => b.name === ref) : r.branches.find((b) => b.name === r.default_branch)
  return hit?.sha ?? (ref || 'HEAD')
}

/** Fetch what a page needs before it is opened: called when the pointer or keyboard reaches its link. */
export async function ahead(client: QueryClient, href: string) {
  const url = new URL(href, location.href), at = url.searchParams, part = url.pathname.split('/').filter(Boolean).map(decodeURIComponent)
  const now = (o: { queryKey: readonly unknown[] }) => client.prefetchQuery({ staleTime: 3000, ...o } as Parameters<QueryClient['prefetchQuery']>[0])
  if (!part.length) return Promise.all([now(q.overview()), now(q.attention())])
  if (part[0] === 'runs') return now(q.runs('', at.get('page') ?? ''))
  if (part[0] === 'run' && part[1]) return now(q.run(part[1]))
  if (part[0] === 'backup') return now(q.full())
  if (part[0] === 'phone') return now(q.phone())
  if (part[0] === 'apps') return Promise.all([now(q.watch()), now(q.apps(''))])
  if (part[0] !== 'r' || !part[1]) return
  const repo = part[1]
  if (!PHONE) now(q.folders(repo)) // not waited for: the page can do without it
  await now(q.repo(repo))
  const r = client.getQueryData(q.repo(repo).queryKey)
  if (!r || r.status !== 'ready' || r.empty) return
  const sha = shaOf(r, at.get('ref')), path = at.get('path') ?? ''
  if (!part[2]) return now(q.tree(repo, sha, path))
  if (part[2] === 'file') return now(q.file(repo, sha, path))
  if (part[2] === 'commits') return now(q.commits(repo, sha, path, at.get('page') ?? ''))
  if (part[2] === 'commit' && part[3]) return now(q.commit(repo, part[3]))
  if (part[2] === 'branches') return now(q.branches(repo))
  if (part[2] === 'review') {
    const o = q.review(repo, at.get('branch') ?? '')
    await now(o)
    const d = client.getQueryData(o.queryKey)
    return d?.ahead && d.base ? now(q.changes(repo, d.base, d.sha)) : undefined
  }
  if (part[2] === 'pipelines') return Promise.all([now(q.pipelines(repo)), now(q.runs(repo, at.get('page') ?? ''))])
  if (part[2] === 'apps') return now(q.apps(repo))
  if (part[2] === 'settings') return Promise.all([now(q.secrets(repo)), now(q.backup(repo)), now(q.buttons(repo))])
}

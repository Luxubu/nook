// Each worker gets its own Nook, with its own data and port.
import { test as base, expect, type Page } from '@playwright/test'
import { execFileSync, spawn, type ChildProcess } from 'node:child_process'
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'

const SOURCE = process.env.NOOK_SOURCE! // set by inside.sh

export class Nook {
  p?: ChildProcess
  dir = mkdtempSync('/tmp/nook-')
  n = 0
  constructor(readonly port: number) {}
  get url() { return `http://localhost:${this.port}` }
  async start() {
    const out = join(this.dir, 'log')
    this.p = spawn('bash', ['-c', `cd "$NOOK_SOURCE" && exec python3 -m nookd >> ${out} 2>&1`], { env: { ...process.env, PYTHONPATH: join(SOURCE, 'tests/ui/.deps'), NOOK_DATA: join(this.dir, 'data'), NOOK_PORT: String(this.port), NOOK_NOTIFY: 'off', NOOK_CHECK: '1', NOOK_OPEN: join(this.dir, 'opened'), NOOK_PROGRAMS: join(this.dir, 'programs'), NOOK_TAILSCALE: join(this.dir, 'tailscale'), NOOK_KEYCHAIN: join(this.dir, 'keychain'), NOOK_CLOUDFLARE: `http://127.0.0.1:${this.port + 9}`, NOOK_OUTSIDE: `http://127.0.0.1:${this.port + 9}/outside`, NOOK_CLOUDFLARED: join(this.dir, 'cloudflared') } })
    for (let i = 0; i < 100; i++) { try { if ((await fetch(this.url + '/api/status')).ok) return } catch {} await new Promise((r) => setTimeout(r, 100)) }
    throw new Error(readFileSync(out, 'utf8'))
  }
  async stop() { const p = this.p!; const gone = new Promise((r) => p.once('exit', r)); p.kill('SIGTERM'); await gone }
  async api(method: string, path: string, data?: unknown) {
    const r = await fetch(this.url + '/api' + path, { method, headers: { 'X-Nook': '1', Connection: 'close' /* a kept one may just be timing out */ }, body: data ? JSON.stringify(data) : undefined })
    const out = await r.json()
    if (!r.ok) throw new Error(`${method} ${path}: ${out.error}`)
    return out
  }
  git(dir: string, ...args: string[]) { return execFileSync('git', ['-c', 'user.name=Test Person', '-c', 'user.email=t@example.com', ...args], { cwd: dir, stdio: 'pipe' }).toString() }
  write(dir: string, files: Record<string, string | Buffer>) { for (const [f, s] of Object.entries(files)) { mkdirSync(dirname(join(dir, f)), { recursive: true }); writeFileSync(join(dir, f), s) } }
  /** A new repo with these files, pushed the usual way. */
  async repo(name: string, files: Record<string, string | Buffer>, opts: { mac?: boolean } = {}) {
    name = `${name}-${++this.n}`
    await this.api('POST', '/repos', { name })
    if (opts.mac) await this.api('PATCH', `/repos/${name}`, { allow_mac: true })
    const dir = join(this.dir, name)
    mkdirSync(dir); this.git(dir, 'init', '-qb', 'main'); this.git(dir, 'remote', 'add', 'nook', `${this.url}/${name}.git`)
    await this.push(dir, files, 'First commit')
    return { name, dir }
  }
  async push(dir: string, files: Record<string, string | Buffer>, message: string, branch = 'main') {
    this.write(dir, files); this.git(dir, 'add', '-A'); this.git(dir, 'commit', '-qm', message); this.git(dir, 'push', '-q', 'nook', `HEAD:${branch}`)
  }
}

export const test = base.extend<{ clean: void }, { nook: Nook }>({
  nook: [async ({}, use, info) => { const n = new Nook(5200 + info.workerIndex * 20); await n.start(); await use(n); await n.stop(); const log = readFileSync(join(n.dir, 'log'), 'utf8'); if (log.includes('Traceback')) throw new Error(log) }, { scope: 'worker', timeout: 30_000 }],
  baseURL: async ({ nook }, use) => use(nook.url),
  // Every test also fails if the page reports an error, or breaks Nook's security policy.
  // (2152398850 is how Firefox reports a font it was still loading when the test left the page.)
  clean: [async ({ page }, use, info) => {
    const bad: string[] = []
    page.on('pageerror', (e) => { if (!/access control checks/.test(String(e))) bad.push(String(e)) }) // how Safari's engine reports a request cut off by leaving the page
    page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|ERR_CONNECTION_REFUSED|NetworkError|access control checks|download failed.*status=2152398850/.test(m.text())) bad.push(m.text()) })
    await use()
    if (!info.annotations.some((a) => a.type === 'errors-expected')) expect(bad).toEqual([])
  }, { auto: true }],
})
export { expect }
/** Only in Chrome: taking a picture adds a style to the page, which Safari's engine reports as breaking the security policy. */
export const shot = async (page: Page, name: string) => { if (page.context().browser()?.browserType().name() === 'chromium') await page.screenshot({ path: `/shots/${name}.png` }) }

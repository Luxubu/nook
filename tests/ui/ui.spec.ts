import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { crc32, deflateSync } from 'node:zlib'
import { AxeBuilder } from '@axe-core/playwright'
import { expect, shot, test } from './nook'

// a 10 by 10 picture
const PNG = (() => {
  const part = (t: string, d: Buffer) => { const b = Buffer.concat([Buffer.from(t), d]), n = Buffer.alloc(4), c = Buffer.alloc(4); n.writeUInt32BE(d.length); c.writeUInt32BE(crc32(b)); return Buffer.concat([n, b, c]) }
  return Buffer.concat([Buffer.from('89504e470d0a1a0a', 'hex'), part('IHDR', Buffer.from('0000000a0000000a0802000000', 'hex')), part('IDAT', deflateSync(Buffer.alloc(310))), part('IEND', Buffer.alloc(0))])
})()
const FILES = {
  'README.md': '# Hello\n\nSee [the guide](docs/guide.md) and [the docs](docs/).\n\n![dot](docs/dot.png)\n\n[outside](https://example.com)\n',
  'app.py': 'def hello(name):\n    """Say hello.\n    Twice."""\n    return f"hi {name}"  # a note\n', 'docs/guide.md': '# The guide\n\nBack to [the code](../app.py).\n',
  'docs/dot.png': PNG, 'data.bin': Buffer.from([0, 1, 2, 0]), 'long.txt': Array.from({ length: 3000 }, (_, i) => `line ${i + 1}`).join('\n') + '\n',
}
const JOB = (run: string) => `name: Check\non:\n  push:\n  workflow_dispatch:\njobs:\n  test:\n    runs-on: mac\n    steps:\n      - name: Say it\n        run: |\n${run.split('\n').map((l) => '          ' + l).join('\n')}\n`
const FLOW = '.nook/workflows/check.yml'
// public links in each state they can be in
const LINKS = (() => {
  const l = (id: number, more: object) => ({ id, app_id: 900 + id, app: 'web', repo: `project-${id}`, host: `a-project-with-quite-a-long-name-${id}.example.com`, emails: ['me@example.com'], state: 'on', error: null, step: null, left: false, stopped: false, down: false, hours: 24, until: Date.now() / 1000 + 80_000, trouble: null, since: null, last: null, created: 1, ...more })
  return { tunnel: { program: true, connected: true, error: null }, links: [l(1, { emails: ['a@example.com', 'b@example.com'], last: { from: 1.78e9, to: 1.78e9 + 540, why: 'This Mac was asleep.' } }), l(6, { until: null, hours: null, trouble: "Its email check was changed at Cloudflare, so Nook can't tell who can open it. Turn the link off and share the app again.", since: 1 }), l(7, { down: true }), l(2, { stopped: true }), l(3, { state: 'starting', step: 'Making the email check…' }), l(4, { state: 'off', left: true, error: "Nook couldn't remove everything at Cloudflare yet: Cloudflare can't be reached." }), l(5, { state: 'off', error: 'a-project-with-quite-a-long-name-5.example.com is already in use at Cloudflare. Choose another name.' })] }
})()
const opened = (dir: string) => () => { try { return readFileSync(`${dir}/opened`, 'utf8') } catch { return '' } } // what Nook asked macOS to open; there is no file before the first time

test('first visit, then a new repo that fills itself when code arrives @every', async ({ page, nook }) => {
  await page.route('**/api/overview', (r) => r.fulfill({ json: { repos: [], runs: [], apps: [] } }))
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Your code, tested and running on this Mac.' })).toBeVisible()
  await shot(page, 'welcome')
  await page.unroute('**/api/overview')
  await page.getByRole('link', { name: /Try the example/ }).click()
  await expect(page.getByLabel('Name')).toHaveValue('hello-nook')
  await page.getByText('An existing repo').click()
  await page.getByLabel('Address to copy from').fill('https://example.com/me/some-thing.git')
  await expect(page.getByLabel('Name')).toHaveValue('some-thing')
  await page.getByText('Nothing', { exact: true }).click()
  const name = `fresh-${test.info().project.name}-${Date.now() % 1e5}`
  await page.getByLabel('Name').fill('bad name!')
  await page.getByRole('button', { name: 'Create repo' }).click()
  await expect(page.getByRole('alert')).toContainText('Names can use letters')
  await page.getByLabel('Name').fill(name)
  await page.getByRole('button', { name: 'Create repo' }).click()
  await expect(page.getByRole('heading', { name: 'Push your code here' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name })).toBeVisible()
  const dir = `${nook.dir}/${name}`
  nook.write(dir, { 'a.txt': 'x' }); nook.git(dir, 'init', '-qb', 'main'); nook.git(dir, 'remote', 'add', 'nook', `${nook.url}/${name}.git`)
  await nook.push(dir, {}, 'It arrived')
  await expect(page.getByRole('link', { name: 'It arrived' }).first()).toBeVisible()
})

test('the example waits until Docker is open @every', async ({ page, nook }) => {
  let docker = false
  await page.route('**/api/status', (r) => r.fulfill({ json: { docker, free_gb: 50, down: 0, backup: null } }))
  await page.goto('/new?start=example')
  const main = page.getByRole('main'), create = page.getByRole('button', { name: 'Create repo' })
  await expect(main).toContainText("Docker, which isn't running")
  await expect(create).toBeDisabled()
  await shot(page, 'example-without-docker')
  await page.getByText('Nothing', { exact: true }).click() // the others don't need it
  await expect(create).toBeEnabled()
  await page.getByText('The example site').click()
  await main.getByRole('button', { name: 'Open Docker' }).click()
  await expect(main.getByRole('status')).toContainText('Opening Docker')
  expect(opened(nook.dir)()).toContain('-a\tDocker\n')
  docker = true
  await expect(create).toBeEnabled()
  await expect(page.getByText(/isn't running/)).toHaveCount(0)
})

test('Docker that cannot be opened, or closes at the last moment', async ({ page }) => {
  await page.route('**/api/status', (r) => r.fulfill({ json: { docker: false, free_gb: 50, down: 0, backup: null } }))
  await page.route('**/api/docker/open', (r) => r.fulfill({ status: 400, json: { error: "Nook couldn't open Docker Desktop." } }))
  await page.goto('/')
  const nav = page.getByRole('navigation', { name: 'Main' })
  await nav.getByRole('button', { name: 'Open Docker' }).click()
  await expect(page.getByText("Nook couldn't open Docker Desktop.")).toBeVisible()
  await expect(nav.getByRole('button', { name: 'Open Docker' })).toBeEnabled()
  await page.unroute('**/api/status')
  await page.route('**/api/status', (r) => r.fulfill({ json: { docker: true, free_gb: 50, down: 0, backup: null } }))
  await page.route('**/api/repos', (r) => r.fulfill({ status: 409, json: { error: "The example needs Docker, which isn't running." } }))
  await page.goto('/new?start=example')
  await page.getByRole('button', { name: 'Create repo' }).click()
  await expect(page.getByRole('alert')).toContainText('The example needs Docker')
})

test('Docker is mentioned once on each page @every', async ({ page, nook }) => {
  let docker = false
  await nook.repo('any', FILES)
  const w = WATCH(), gone = watched({ key: 'app:9', kind: 'nook', name: 'mine', original: 'mine', repo: 'any', state: 'unknown', note: "Docker isn't running." })
  const need = { ready: true, items: [{ key: 'docker', tone: 'bad', text: "Docker isn't running", note: 'Your Docker apps and pipelines need it.', to: '/apps', action: 'See apps' }] }
  await page.route('**/api/status', (r) => r.fulfill({ json: { docker, free_gb: 50, down: 0, backup: null } }))
  await page.route('**/api/attention', (r) => r.fulfill({ json: docker ? { ready: true, items: [] } : need }))
  await page.route('**/api/watch', (r) => r.fulfill({ json: { ...w, docker, items: down ? [gone, w.items[2]] : [gone] } }))
  await page.route('**/api/docker/open', (r) => r.fulfill({ json: { ok: true } }))
  let down = false
  const said = page.getByText(/Docker isn't running/), button = page.getByRole('button', { name: 'Open Docker' }), main = page.getByRole('main'), nav = page.getByRole('navigation', { name: 'Main' })
  await page.goto('/runs')
  await expect(nav.getByRole('button', { name: 'Open Docker' })).toBeVisible() // this page says nothing about it, so the menu does
  for (const u of ['/', '/apps']) {
    await page.goto(u)
    await expect(main.getByRole('button', { name: 'Open Docker' })).toBeVisible()
    await expect(button).toHaveCount(1); await expect(said).toHaveCount(1)
    await shot(page, 'docker-off-' + (u.slice(1) || 'home'))
  }
  await expect(main.getByRole('heading', { name: 'Off for now' })).toBeVisible()
  await expect(main).not.toContainText("Can't tell")
  down = true // something else is down as well: both are said
  await expect(main).toContainText('shop is down')
  await expect(button).toHaveCount(1); await expect(said).toHaveCount(1)
  await button.click()
  await expect(main.getByRole('status').filter({ hasText: 'Opening Docker' })).toBeVisible()
  await nav.getByRole('link', { name: 'Runs', exact: true }).click()
  await expect(nav).toContainText('Opening Docker') // still known on another page
  docker = true
  await expect(page.getByText(/Opening Docker|Docker isn't running/)).toHaveCount(0)
})

test('the home page is quiet while all is well', async ({ page }) => {
  const job = (name: string, status: string) => ({ id: 1, key: name, name, status, started: 1, finished: 2 })
  const run = (status: string) => ({ id: 7, number: 1, name: 'Test and deploy', message: 'Change', status, event: 'push', branch: 'main', sha: 'a'.repeat(40), created: 1, started: 1, finished: 2, repo: 'shop', jobs: [job('test', status), job('deploy', 'success')] })
  const app = (o: object) => ({ id: 3, name: 'shop', type: 'docker', port: 3999, status: 'running', desired: 'running', note: null, release_id: 1, repo: 'shop', seen: 'up', ...o })
  let runs = [run('success')], apps = [app({})]
  await page.route('**/api/overview', (r) => r.fulfill({ json: { repos: [{ id: 1, name: 'shop', description: '', status: 'ready', runs, apps, tests: 'success', pipelines: 1, commit: { sha: 'a'.repeat(40), author: 'Sam', time: 1, subject: 'Change', body: '' } }], runs: [], apps: [] } }))
  const main = page.getByRole('main'), few = main.getByRole('list', { name: 'State' }), steps = main.getByRole('list', { name: 'Pipeline' })
  await page.goto('/')
  await expect(few).toHaveText(/^Live\s*localhost:3999$/)
  await expect(steps).toHaveCount(0)
  await shot(page, 'home-quiet')
  apps = []; await page.reload(); await expect(few).toHaveText('Passed')
  apps = [app({ status: 'stopped', seen: 'stopped' })]; await page.reload(); await expect(few).toHaveText('Stopped')
  apps = [app({ seen: 'unknown' })]; await page.reload(); await expect(few).toHaveText('Off for now') // Docker is closed
  apps = [app({ status: 'crashed', seen: 'unknown' })]; await page.reload(); await expect(few).toHaveText('Off for now')
  apps = [app({ status: 'crashed', seen: 'down' })]; await page.reload(); await expect(steps).toContainText('Crashed')
  apps = [app({ seen: 'down' })]; await page.reload(); await expect(steps).toContainText('Down'); await expect(few).toHaveCount(0) // it runs, but gives no answer
  apps = [app({ status: 'deploying' })]; await page.reload(); await expect(steps).toContainText('deploy')
  apps = [app({})]; runs = [run('failed')]; await page.reload(); await expect(steps).toContainText('Failedtest')
  runs = [run('running')]; await page.reload(); await expect(steps).toContainText('Runningtest')
  runs = [run('success')]; await page.reload(); await expect(few).toContainText('Live')
})

test('importing: a copy that works and one that does not', async ({ page, nook }) => {
  const { dir } = await nook.repo('source', FILES)
  await page.goto('/new?start=import')
  await page.getByLabel('Address to copy from').fill(dir)
  await page.getByLabel('Name').fill('copied')
  await page.getByRole('button', { name: 'Create repo' }).click()
  await expect(page.getByRole('link', { name: 'app.py' })).toBeVisible()
  await page.goto('/new?start=import')
  await page.getByLabel('Address to copy from').fill(nook.url + '/nothing-here.git')
  await page.getByRole('button', { name: 'Create repo' }).click()
  await expect(page.getByRole('heading', { name: "The import didn't work" })).toBeVisible()
  await page.getByRole('button', { name: 'Remove it and try again' }).click()
  await expect(page).toHaveURL(/new\?start=import/)
})

test('the folder to work in, and old copies @every', async ({ page, nook }) => {
  const { name, dir } = await nook.repo('place', FILES), old = `${nook.dir}/older/${name}`
  nook.git(nook.dir, 'clone', '-q', dir, old); nook.git(old, 'remote', 'set-url', 'origin', `https://github.com/me/${name}.git`)
  for (const a of ['Cursor', 'Zed']) mkdirSync(`${nook.dir}/programs/${a}.app`, { recursive: true })
  await page.goto(`/r/${name}`)
  const line = page.getByRole('group', { name: 'Folder on this Mac' })
  // Choosing where Nook looks
  await expect(line).toContainText('No folder on this Mac yet')
  const more = line.getByRole('button', { name: 'More for this folder' })
  await more.click(); await page.getByRole('menuitem', { name: 'Folder settings' }).click()
  await page.getByLabel('Where your projects are').fill('/nowhere')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('alert')).toContainText('There is no folder called /nowhere')
  await page.getByLabel('Where your projects are').fill(nook.dir)
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(line).toContainText(dir)
  await expect(line).toContainText('Up to date with Nook')
  await shot(page, 'folder')
  nook.write(dir, { 'app.py': 'changed' })
  await expect(line).toContainText('1 change not committed')
  // The editor is asked for once
  await line.getByRole('button', { name: 'Open in editor' }).click()
  await page.getByText('Zed', { exact: true }).click()
  await page.getByRole('button', { name: 'Open', exact: true }).click()
  await line.getByRole('button', { name: 'Open in Zed' }).click()
  await expect.poll(() => readFileSync(`${nook.dir}/opened`, 'utf8').split(`Zed.app\t${dir}\n`).length).toBe(3)
  // The menu: by keyboard, closed by Escape and by a click elsewhere, and closed by its own button
  await more.focus(); await page.keyboard.press('Enter')
  await expect(page.getByRole('menuitem', { name: 'Copy path' })).toBeFocused()
  await shot(page, 'folder-menu')
  await page.keyboard.press('ArrowDown')
  await expect(page.getByRole('menuitem', { name: 'Show in Finder' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menuitem')).toHaveCount(0)
  await more.click(); await more.click()
  await expect(page.getByRole('menuitem')).toHaveCount(0)
  await more.click(); await page.getByRole('heading', { name, level: 1 }).click()
  await expect(page.getByRole('menuitem')).toHaveCount(0)
  await more.click(); await page.getByRole('menuitem', { name: 'Show in Finder' }).click()
  await expect.poll(opened(nook.dir)).toContain(`-R\t${dir}\n`)
  // Old copies
  await line.getByRole('button', { name: '1 old or separate copy' }).click()
  await expect(page.getByRole('dialog')).toContainText(`Pushes to github.com/me/${name}`)
  await shot(page, 'folder-copies')
  await page.getByRole('button', { name: 'Close', exact: true }).click()
  // A second clone gets a warning
  await page.getByRole('button', { name: 'Clone', exact: true }).click()
  await expect(page.getByRole('dialog')).toContainText('You already work on this in')
  await page.keyboard.press('Escape')
  await page.setViewportSize({ width: 390, height: 800 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await shot(page, 'folder-phone')
})

test('what needs attention, and every pipeline on the card @every', async ({ page, nook }) => {
  const flow = (n: string, run: string) => JOB(run).replace('name: Check', `name: ${n}`)
  const { name, dir } = await nook.repo('watchful', { '.nook/workflows/a.yml': flow('Full', 'echo "FAIL adds up"; echo "3 passed, 1 failed"; exit 1'), '.nook/workflows/b.yml': flow('Small', 'echo "27 passed, 0 failed, 2 skipped"') }, { mac: true })
  await page.goto('/')
  const need = page.getByRole('region', { name: 'Needs attention' }), row = need.getByRole('listitem').filter({ hasText: `Full failed in ${name}` })
  await expect(row).toBeVisible({ timeout: 20000 })
  await expect(need).toContainText('No full backup yet')
  const card = page.getByRole('main').getByRole('list', { name: 'Pipelines' }).filter({ hasText: 'Full' }).first()
  await expect(card).toContainText('FailedFull'); await expect(card).toContainText('PassedSmall')
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: `Failed ${name}` })).toBeVisible()
  await shot(page, 'attention')
  await row.getByRole('link', { name: /See why/ }).click()
  const got = page.getByRole('region', { name: 'Test results' })
  await expect(got).toContainText('1 failed, 3 passed')
  await expect(got.getByRole('list', { name: 'Failed tests' })).toHaveText('adds up')
  await shot(page, 'results-failed')
  await page.goto(`/r/${name}`)
  await page.getByRole('main').getByRole('link', { name: /Small/ }).click()
  await expect(page.getByRole('region', { name: 'Test results' })).toContainText('27 passed, 0 failed, 2 skipped')
  // Unpushed work opens its folder
  await nook.api('PUT', '/folders', { roots: [nook.dir] }); nook.write(dir, { 'new.txt': 'x' })
  await page.goto('/')
  const mine = need.getByRole('listitem').filter({ hasText: `${name} has work you haven't pushed` })
  await expect(mine).toContainText('main · 1 change not committed')
  await mine.getByRole('button', { name: /Open folder/ }).click()
  await expect.poll(opened(nook.dir)).toContain(`-R\t${dir}\n`)
  await page.setViewportSize({ width: 390, height: 800 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await shot(page, 'attention-phone')
  await page.setViewportSize({ width: 1280, height: 800 })
  // Nothing to do
  await page.route('**/api/attention', (r) => r.fulfill({ json: { items: [], ready: true } }))
  await expect(page.getByText('All good.')).toBeVisible({ timeout: 8000 })
  await expect(need).toHaveCount(0)
  await shot(page, 'all-good')
  await nook.api('DELETE', `/repos/${name}`)
})

test('an answer that is cut off changes nothing on the page', async ({ page, nook }) => {
  const { name } = await nook.repo('kept', FILES)
  await page.goto('/')
  const card = page.getByRole('main').getByRole('heading', { name })
  await expect(card).toBeVisible()
  let cut = 0
  await page.route(/\/api\/(overview|attention|status)$/, (r) => { cut++; return r.fulfill({ contentType: 'application/json', body: '{"repos": [{"na' }) })
  await expect.poll(() => cut, { timeout: 9000 }).toBeGreaterThan(2)
  await expect(card).toBeVisible()
})

test('many jobs and many failed tests in one run', async ({ page }) => {
  const step = { id: 1, name: 'cargo test', status: 'failed', started: 1, finished: 2 }, job = (o: object) => ({ key: 'a', needs: [], status: 'failed', started: 1, finished: 2, where: 'rust', port: null, steps: [step], broke: 'cargo test', ...o })
  await page.route('**/api/runs/7', (r) => r.fulfill({ json: { id: 7, number: 1, file: 'a.yml', name: 'Test', event: 'push', branch: 'main', sha: 'c'.repeat(40), message: 'A change', status: 'failed', error: null, created: 1, started: 1, finished: 2, repo: 'none', jobs: [
    job({ id: 1, key: 'new', name: 'Newest Rust', tests: { passed: 1841, failed: 25, skipped: 0, names: Array.from({ length: 25 }, (_, i) => `part::check_${i}`) } }),
    job({ id: 2, key: 'old', name: 'Oldest Rust', broke: 'Clippy', tests: { passed: 1866, failed: 0, skipped: 3, names: [] } })] } }))
  await page.route('**/api/steps/1/log*', (r) => r.fulfill({ json: { text: 'x\n', offset: 2, done: true } }))
  await page.goto('/run/7')
  const got = page.getByRole('region', { name: 'Test results' })
  await expect(got).toContainText('25 failed, 1,841 passed'); await expect(got).toContainText('and 15 more in the log below')
  await expect(got).toContainText('“Clippy” failed for another reason')
  await got.getByRole('button', { name: 'Oldest Rust' }).click()
  await expect(page.getByRole('main').getByRole('heading', { name: 'Oldest Rust' })).toBeVisible()
  await shot(page, 'results-many')
})

test('looking at code @every', async ({ page, nook }) => {
  const { name, dir } = await nook.repo('code', FILES)
  await nook.push(dir, { 'docs/more.txt': 'more' }, 'Second commit')
  nook.git(dir, 'checkout', '-qb', 'side'); await nook.push(dir, { 'only-here.txt': 's' }, 'On the side', 'side')
  await page.goto(`/r/${name}`)
  await expect(page.locator('.md h1')).toHaveText('Hello')
  await expect(page.locator('.md img')).toHaveJSProperty('naturalWidth', 10)
  await expect(page.locator('.md a', { hasText: 'outside' })).toHaveAttribute('target', '_blank')
  await expect(page.getByRole('link', { name: '2 commits' })).toBeVisible()
  // links in a README open without loading Nook again
  await page.evaluate(() => { (window as never as { kept: boolean }).kept = true })
  await page.getByRole('link', { name: 'the guide' }).click()
  await expect(page.locator('.md h1')).toHaveText('The guide')
  await page.getByRole('link', { name: 'the code' }).click()
  await expect(page.locator('.code')).toContainText('def hello(name):')
  await expect(page.locator('.code .y-k, .code .y-kn, .code .y-kd').first()).toHaveText('def')
  expect(await page.evaluate(() => (window as never as { kept?: boolean }).kept)).toBe(true)
  await page.goBack(); await page.goBack()
  await page.getByRole('link', { name: 'docs', exact: true }).click()
  await expect(page.getByRole('link', { name: 'more.txt' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Path' })).toContainText('docs')
  await page.getByRole('link', { name: 'guide.md' }).click()
  await page.getByRole('link', { name: 'Show source' }).click()
  await expect(page.locator('.code')).toContainText('# The guide')
  await page.goto(`/r/${name}`)
  await page.getByLabel('Branch or tag').selectOption('side')
  await expect(page.getByRole('link', { name: 'only-here.txt' })).toBeVisible()
  await page.getByRole('link', { name: 'only-here.txt' }).click()
  await expect(page).toHaveURL(/ref=side/)
  await page.goto(`/r/${name}/file?path=data.bin`)
  await expect(page.getByText("This file isn't text")).toBeVisible()
  await page.goto(`/r/${name}/file?path=docs/dot.png`)
  await expect(page.getByRole('img', { name: 'docs/dot.png' })).toHaveJSProperty('naturalWidth', 10)
  // the line numbers stay beside their lines, all the way down
  await page.goto(`/r/${name}/file?path=long.txt`)
  await expect(page.locator('.code')).toContainText('line 3000')
  const [a, b] = await page.locator('.code pre').evaluateAll((p) => p.map((x) => x.getBoundingClientRect().height))
  expect(Math.abs(a - b)).toBeLessThan(2)
  await page.goto(`/r/${name}/file?path=missing.txt`)
  await expect(page.getByText('There is no file called')).toBeVisible()
  await page.goto('/r/nobody')
  await expect(page.getByText('There is no repo called')).toBeVisible()
  await page.goto('/what/is/this')
  await expect(page.getByText('There is no page at this address')).toBeVisible()
})

test('going back returns to where you were', async ({ page, nook }) => {
  const { name } = await nook.repo('scroll', Object.fromEntries(Array.from({ length: 80 }, (_, i) => [`file-${String(i).padStart(2, '0')}.txt`, `${i}`])))
  await page.goto(`/r/${name}`)
  await page.getByRole('link', { name: 'file-70.txt' }).scrollIntoViewIfNeeded()
  const y = await page.evaluate(() => scrollY)
  expect(y).toBeGreaterThan(500)
  await page.getByRole('link', { name: 'file-70.txt' }).click()
  await expect(page.locator('.code')).toContainText('70')
  expect(await page.evaluate(() => scrollY)).toBe(0)
  await page.goBack()
  await expect.poll(() => page.evaluate(() => scrollY)).toBe(y)
})

test('writing files @every', async ({ page, nook }) => {
  const { name, dir } = await nook.repo('edit', FILES)
  await page.goto(`/r/${name}`)
  await page.getByRole('link', { name: 'Add file' }).click()
  await page.getByLabel('File name').fill('app.py')
  await page.getByLabel('Content', { exact: true }).fill('x')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('alert')).toContainText('already a file called')
  await page.getByLabel('File name').fill('new/note.txt')
  await page.getByLabel('Content', { exact: true }).fill('one\n')
  await page.getByLabel('Content', { exact: true }).press('End'); await page.getByLabel('Content', { exact: true }).press('Tab')
  await expect(page.getByLabel('Content', { exact: true })).toHaveValue(/ {2}/)
  await page.getByLabel('What changed?').fill('Write a note')
  await page.getByLabel('Content', { exact: true }).press('ControlOrMeta+s')
  await expect(page.locator('.code')).toContainText('one')
  await expect(page.getByRole('link', { name: 'Write a note' })).toBeVisible()
  // a new name for the same file
  await page.getByRole('link', { name: 'Edit', exact: true }).click()
  await page.getByLabel('File name').fill('new/renamed.txt'); await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('navigation', { name: 'Path' })).toContainText('renamed.txt')
  await page.getByRole('navigation', { name: 'Path' }).getByRole('link', { name: 'new' }).click()
  await expect(page.getByRole('link', { name: 'renamed.txt', exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'note.txt', exact: true })).toHaveCount(0)
  await page.getByRole('link', { name: 'renamed.txt', exact: true }).click()
  // leaving with changes asks first
  await page.getByRole('link', { name: 'Edit', exact: true }).click()
  await page.getByLabel('Content', { exact: true }).fill('changed')
  await page.getByRole('link', { name: 'Commits' }).click()
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByLabel('Content', { exact: true })).toHaveValue('changed')
  // someone else pushed in the meantime: nothing typed is lost, and nothing is overwritten
  nook.git(dir, 'pull', '-q', 'nook', 'main'); await nook.push(dir, { 'other.txt': 'o' }, 'Meanwhile')
  await page.waitForTimeout(3000)
  await expect(page.getByLabel('Content', { exact: true })).toHaveValue('changed')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('alert')).toContainText('changed while you were editing')
  await page.getByRole('link', { name: 'Commits' }).click()
  await page.getByRole('button', { name: 'Leave' }).click()
  await expect(page.getByRole('link', { name: 'Meanwhile' })).toBeVisible()
  await page.goto(`/r/${name}/file?path=other.txt`)
  await page.getByRole('button', { name: 'Delete' }).click()
  await page.getByRole('button', { name: 'Delete file' }).click()
  await expect(page.getByText('File deleted')).toBeVisible()
  await expect(page.getByRole('link', { name: 'other.txt', exact: true })).toHaveCount(0)
})

test('a pipeline, from starter to live output @every', async ({ page, nook }) => {
  const { name } = await nook.repo('flow', { 'a.txt': 'a' }, { mac: true })
  await page.goto(`/r/${name}/pipelines`)
  await page.getByRole('link', { name: 'Set up a pipeline' }).click()
  await expect(page.getByLabel('File name')).toHaveValue(/pipeline\.yml$/)
  await page.getByLabel('Content', { exact: true }).fill('on: push\njobs: nope')
  await expect(page.locator('form [aria-live]').first()).toContainText('jobs')
  await page.getByLabel('Content', { exact: true }).fill(JOB('echo first; sleep 2\nprintf "\\033[32mgreen words\\033[0m\\n"; sleep 3; echo last'))
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page).toHaveURL(/\/run\/\d+/)
  await expect(page.getByRole('log')).toContainText('first')
  await expect(page.getByRole('log')).not.toContainText('last')
  await expect(page.locator('.t-g')).toHaveText('green words')
  await expect(page.locator('.t-g')).toHaveCSS('color', 'rgb(134, 239, 172)')
  await expect(page.getByRole('button', { name: 'Run again' })).toBeVisible({ timeout: 15000 })
  await expect(page.getByRole('log')).toContainText('last') // still open, for whoever was reading it
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: `Passed ${name}` })).toBeVisible({ timeout: 1500 })
  await shot(page, `run-${test.info().project.name}`)
  await page.getByRole('button', { name: 'Run again' }).click()
  await expect(page.getByRole('button', { name: 'Cancel' })).toBeVisible()
  await expect(page.getByRole('log')).toContainText('first')
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByText('Cancelled').first()).toBeVisible()
  await page.getByRole('link', { name: 'Check', exact: true }).click()
  await expect(page.getByText('Runs on every push')).toBeVisible()
  await page.getByRole('button', { name: 'Run Check' }).click()
  await expect(page).toHaveURL(/\/run\/\d+/)
  await page.getByRole('button', { name: 'Cancel' }).click()
})

test('a failing run opens at the step that failed', async ({ page, nook }) => {
  const { name } = await nook.repo('fails', { [FLOW]: JOB('echo "about to break"; exit 3') }, { mac: true })
  await page.goto('/runs')
  await page.getByRole('listitem').filter({ hasText: name }).getByRole('link', { name: 'First commit' }).click()
  await expect(page.getByRole('log')).toContainText('about to break')
  await expect(page.getByRole('main').getByText('Failed').first()).toBeVisible()
})

test('a long log stays quick and ends at the end', async ({ page, nook }) => {
  const { name } = await nook.repo('long', { [FLOW]: JOB('for i in $(seq 20000); do echo "row $i"; done') }, { mac: true })
  await page.goto(`/r/${name}/pipelines`)
  await page.getByRole('link', { name: 'First commit' }).click()
  await expect(page.getByRole('button', { name: 'Run again' })).toBeVisible({ timeout: 20000 })
  if (!(await page.getByRole('log').count())) await page.getByRole('button', { name: /Say it/ }).click()
  await expect(page.getByRole('log')).toContainText('row 20000')
  expect(await page.getByRole('log').evaluate((e) => [e.childElementCount <= 5000, Math.abs(e.scrollHeight - e.scrollTop - e.clientHeight) < 5])).toEqual([true, true])
})

test('an app that deploys, goes back a version, stops and is removed', async ({ page, nook }) => {
  const port = nook.port + 5, flow = `on: push\njobs:\n  ship:\n    deploy: {type: static, port: ${port}, folder: .}\n`
  const { name, dir } = await nook.repo('site', { 'index.html': 'one', [FLOW]: flow })
  await page.goto(`/r/${name}/apps`)
  await expect(page.getByText('Live')).toBeVisible({ timeout: 20000 })
  await nook.push(dir, { 'index.html': 'two' }, 'Second version')
  await expect(page.getByRole('listitem').filter({ hasText: 'Second version' }).getByText('Current')).toBeVisible({ timeout: 20000 })
  expect(await (await fetch(`http://localhost:${port}/`)).text()).toBe('two')
  await page.getByRole('button', { name: 'Use this version' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Use this version' }).click()
  await expect(page.getByRole('listitem').filter({ hasText: 'First commit' }).getByText('Current')).toBeVisible({ timeout: 20000 })
  expect(await (await fetch(`http://localhost:${port}/`)).text()).toBe('one')
  await shot(page, 'repo-apps')
  await page.goto('/apps')
  await page.getByRole('button', { name: new RegExp(name) }).click()
  await page.getByRole('button', { name: 'Stop', exact: true }).click()
  await expect(page.getByRole('button', { name: /Not running/ }).first()).toBeVisible()
  await page.goto(`/r/${name}/apps`)
  await page.getByRole('button', { name: 'Start' }).click()
  await expect(page.getByText('Live')).toBeVisible({ timeout: 20000 })
  await page.getByRole('button', { name: 'Remove' }).click()
  await page.getByRole('button', { name: 'Remove app' }).click()
  await expect(page.getByText('Nothing deployed yet')).toBeVisible()
})

test('commits and changes @every', async ({ page, nook }) => {
  const { name, dir } = await nook.repo('log', FILES)
  for (let i = 1; i <= 34; i++) nook.git(dir, 'commit', '--allow-empty', '-qm', `Change ${i}`)
  await nook.push(dir, { 'app.py': 'def hello(name):\n    return "<b>hi</b>"\n' }, 'Change the greeting\n\nWith a reason.')
  await page.goto(`/r/${name}/commits`)
  await expect(page.getByRole('link', { name: 'Change 34' })).toBeVisible()
  await page.getByRole('link', { name: 'Older' }).click()
  await expect(page.getByRole('link', { name: 'First commit' })).toBeVisible()
  await page.getByRole('link', { name: 'Newer' }).click()
  await page.getByRole('link', { name: 'Change the greeting' }).click()
  await expect(page.getByText('With a reason.')).toBeVisible()
  await expect(page.locator('.code')).toContainText('<b>hi</b>')
  await expect(page.getByText('1 file changed')).toBeVisible()
  await shot(page, `commit-${test.info().project.name}`)
  await page.getByRole('button', { name: /app\.py/ }).click()
  await expect(page.locator('.code')).toHaveCount(0)
  await page.getByRole('link', { name: 'Browse code at this point' }).click()
  await expect(page.getByRole('link', { name: 'app.py' })).toBeVisible()
})

test('review a branch, merge it, and sort out a conflict @every', async ({ page, nook }) => {
  const { name, dir } = await nook.repo('rev', { ...FILES, [FLOW]: JOB('test ! -e broken') }, { mac: true })
  const tested = async (branch: string, want: string) => expect.poll(async () => (await nook.api('GET', `/repos/${name}/review?branch=${branch}`)).tests, { timeout: 20000 }).toBe(want)
  await page.goto(`/r/${name}/branches`)
  await expect(page.getByRole('heading', { name: 'Everything is in main' })).toBeVisible()
  // A branch that passes: it appears by itself, and merging starts what a push to main starts
  nook.git(dir, 'switch', '-qc', 'feat/greet')
  await nook.push(dir, { 'app.py': 'def hello(name):\n    return "<b>hi</b>"\n', 'new.txt': 'new\n' }, 'Change the greeting', 'feat/greet')
  await tested('feat/greet', 'success')
  await expect(page.getByRole('img').or(page.getByText('Tests passed'))).toBeAttached()
  await shot(page, 'branches')
  await page.getByRole('link', { name: 'Review feat/greet' }).click()
  const box = page.getByRole('region', { name: 'Merge' })
  await expect(box).toContainText('Tests passed. Ready to merge.')
  await expect(box).toContainText('Merging runs Check on main.')
  await expect(page.getByText('2 files changed')).toBeVisible()
  await expect(page.locator('.code').first()).toContainText('<b>hi</b>')
  await shot(page, `review-${test.info().project.name}`)
  await box.getByLabel('Delete this branch afterwards').check()
  await box.getByRole('button', { name: 'Merge into main' }).click()
  await expect(page).toHaveURL(/\/run\//)
  await expect(page.getByRole('heading', { name: 'Change the greeting' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Review and merge' })).toHaveCount(0)
  expect((await nook.api('GET', `/repos/${name}`)).branches.map((b: { name: string }) => b.name)).toEqual(['main'])
  // A branch that fails asks first, and one that moved on since the page was read isn't merged
  nook.git(dir, 'switch', '-qc', "it's;odd"); await nook.push(dir, { broken: '', 'app.py': 'mine\n' }, 'Break it', "it's;odd")
  await tested("it's;odd", 'failed')
  await page.goto(`/r/${name}?ref=${encodeURIComponent("it's;odd")}`)
  await page.getByRole('link', { name: 'Review and merge' }).click()
  await expect(box).toContainText("The tests didn't pass")
  await box.getByRole('button', { name: 'Merge into main' }).click()
  await expect(page.getByRole('dialog')).toContainText("Its tests didn't pass, so this could break main.")
  await shot(page, 'review-failed')
  await page.getByRole('button', { name: 'Cancel' }).click()
  // The same lines on both sides: the commands on the page work as they are
  nook.git(dir, 'switch', '-q', 'main'); nook.git(dir, 'merge', '-q', 'feat/greet'); await nook.push(dir, { 'app.py': 'yours\n' }, 'Change it on main')
  await expect(box).toContainText('changed the same lines')
  await expect(box.getByRole('listitem')).toHaveText(['app.py'])
  await shot(page, 'review-conflict')
  const lines = (await box.locator('code').allTextContents()).filter((t) => t.startsWith('git ')).map((t) => t.replaceAll('origin', 'nook'))
  expect(lines).toHaveLength(2)
  const run = (c: string) => { try { return execFileSync('bash', ['-c', c], { cwd: dir, stdio: 'pipe', env: { ...process.env, GIT_AUTHOR_NAME: 'T', GIT_AUTHOR_EMAIL: 't@e.x', GIT_COMMITTER_NAME: 'T', GIT_COMMITTER_EMAIL: 't@e.x' } }).toString() } catch (e) { return String((e as { stdout: Buffer }).stdout) } }
  expect(run(lines[0])).toContain('CONFLICT')
  nook.write(dir, { 'app.py': 'both\n' }); nook.git(dir, 'rm', '-q', 'broken'); run(lines[1])
  await tested("it's;odd", 'success')
  await expect(box).toContainText('Tests passed. Ready to merge.')
  await box.getByRole('button', { name: 'Merge into main' }).click()
  await expect(page).toHaveURL(/\/run\//)
  // Both moved on without touching the same lines: test them together, then merge
  nook.git(dir, 'fetch', '-q', 'nook'); nook.git(dir, 'switch', '-qc', 'apart', 'nook/main^2'); await nook.push(dir, { 'apart.txt': 'a' }, 'Apart', 'apart')
  await tested('apart', 'success')
  await page.goto(`/r/${name}/review?branch=apart`)
  await expect(box).toContainText("haven't been tested together")
  await shot(page, 'review-together')
  await box.getByRole('button', { name: 'Test together' }).click()
  await expect(box.getByRole('button', { name: 'Test together' })).toHaveCount(0)
  await expect(box).toContainText('Tests passed. Ready to merge.')
  await nook.api('DELETE', `/repos/${name}/branch?name=apart`)
  await page.goto(`/r/${name}/branches`)
  await expect(page.getByRole('heading', { name: 'Already in main' })).toBeVisible()
  await page.getByRole('button', { name: "Delete it's;odd" }).click()
  await expect(page.getByRole('dialog')).toContainText('nothing is lost')
  await page.getByRole('button', { name: 'Delete branch' }).click()
  await expect(page.getByRole('heading', { name: 'Everything is in main' })).toBeVisible()
})

test('settings @every', async ({ page, nook }) => {
  await nook.repo('stays', FILES) // with no repos left, the home page would be the welcome page
  const { name, dir } = await nook.repo('set', { ...FILES, '.nook/apps.yml': 'apps:\n  thing:\n    buttons:\n      - {name: Do it, run: echo done}\n' })
  await page.goto(`/r/${name}/settings`)
  const jump = page.getByRole('navigation', { name: 'Settings' })
  await expect(jump.getByRole('link')).toHaveText(['General', 'Secrets', 'GitHub backup', 'Mac jobs', 'App buttons', 'Delete repo'])
  for (const [link, id] of [['App buttons', 'buttons'], ['Secrets', 'secrets'], ['Secrets', 'secrets']]) {
    await jump.getByRole('link', { name: link }).click()
    await expect(page.locator(`#${id}`).getByRole('heading')).toBeInViewport()
  }
  await shot(page, 'settings')
  await page.getByLabel('Description').fill('What this is for')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('What this is for')).toBeVisible()
  await page.getByLabel('Name', { exact: true }).fill('TOKEN'); await page.getByLabel('Value').fill('very secret')
  await page.getByRole('button', { name: 'Save secret' }).click()
  await expect(page.getByLabel('Value')).toHaveValue('')
  await page.getByRole('button', { name: 'Delete TOKEN' }).click(); await page.getByRole('button', { name: 'Delete secret' }).click()
  await expect(page.getByRole('button', { name: 'Delete TOKEN' })).toHaveCount(0)
  const mac = page.getByRole('switch', { name: 'Allow Mac jobs' })
  await mac.click(); await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(mac).not.toBeChecked()
  await mac.click(); await page.getByRole('button', { name: 'Allow', exact: true }).click()
  await expect(mac).toBeChecked()
  await expect.poll(async () => (await nook.api('GET', `/repos/${name}`)).allow_mac).toBe(true)
  await expect(page.locator('#buttons')).toContainText('echo done')
  await page.getByRole('switch', { name: 'Allow app buttons' }).click(); await page.getByRole('button', { name: 'Allow', exact: true }).click()
  await expect(page.getByRole('switch', { name: 'Allow app buttons' })).toBeChecked()
  await page.getByLabel('GitHub address').fill('not an address'); await page.getByRole('button', { name: 'Turn on backup' }).click()
  await expect(page.locator('[role=status] .text-bad')).toBeVisible()
  await page.getByRole('button', { name: `Delete ${name}` }).click()
  await expect(page.getByRole('button', { name: 'Delete repo' })).toBeDisabled()
  await page.getByLabel(/to confirm/).fill(name); await page.getByRole('button', { name: 'Delete repo' }).click()
  await expect(page.getByRole('heading', { name: 'Repos', exact: true })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name })).toHaveCount(0)
})

test('the backup section shows each state', async ({ page, nook }) => {
  const { name } = await nook.repo('back', FILES)
  let b: Record<string, unknown> = { url: 'https://github.com/me/back.git', auto: true, status: 'ok', error: null, sha: 'a'.repeat(40), saved: Date.now() / 1000 - 300, behind: false, target: 'main' }
  await page.route('**/api/repos/*/backup', (r) => r.request().method() === 'GET' ? r.fulfill({ json: { backup: b } }) : r.fulfill({ json: { ok: true } }))
  await page.goto(`/r/${name}/settings#backup`)
  await expect(page.getByText('main is backed up').last()).toBeVisible()
  await expect(page.locator('#backup')).toBeInViewport()
  b = { ...b, status: 'failed', error: "Nook couldn't reach the backup." }
  await expect(page.getByText("Nook couldn't reach the backup.")).toBeVisible()
  const [q] = await Promise.all([page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith('/backup')), page.getByRole('button', { name: 'Back up now' }).click()])
  expect(q.headers()['x-nook']).toBe('1')
})

const watched = (o: object) => ({ kind: 'docker', state: 'up', note: null, since: Date.now() / 1000 - 4000, link: null, alert: true, hidden: false, mem: 320e6, cpu: 6, ports: [], busy: null, result: null, ask: null, buttons: [], locked: [], ...o })
const SHA = 'b'.repeat(40)
const WATCH = () => ({
  docker: true, disk: { free_gb: 33, used_pct: 93, low: false }, alerts: true, ready: true, events: [{ id: 1, at: Date.now() / 1000 - 90, name: 'shop', state: 'down', note: 'It stopped with an error.' }],
  items: [
    watched({ key: 'compose:demo', name: 'Demo', original: 'demo', ports: [8088], link: 'http://127.0.0.1:9090', parts: [{ name: 'app', container: 'demo-app-1', state: 'up' }, { name: 'db', container: 'demo-db-1', state: 'up' }], buttons: [{ repo: 'demo', sha: SHA, name: 'Reset demo', confirm: 'It all goes back.' }] }),
    watched({ key: 'container:locked', name: 'locked', original: 'locked', parts: [{ name: 'locked', container: 'locked', state: 'up' }], locked: [{ repo: 'demo', names: ['Clean up'], own: false }] }),
    watched({ key: 'container:shop', name: 'shop', original: 'shop', state: 'down', note: 'It stopped with an error.', parts: [{ name: 'shop', container: 'shop', state: 'down' }] }),
    watched({ key: 'compose:old', name: 'old', original: 'old', state: 'stopped', parts: [{ name: 'a', container: 'old-a', state: 'stopped' }, { name: 'b', container: 'old-b', state: 'stopped' }], ask: ['a', 'b'] }),
    watched({ key: 'container:shy', name: 'shy', original: 'shy', hidden: true, parts: [{ name: 'shy', container: 'shy', state: 'up' }] }),
  ],
})

test('Docker apps: every control asks for the right thing', async ({ page }) => {
  const w = WATCH(), sent: unknown[] = []
  await page.route('**/api/watch', (r) => r.fulfill({ json: w }))
  await page.route('**/api/watch/do', (r) => { sent.push(r.request().postDataJSON()); return r.fulfill({ json: { ok: true } }) })
  await page.route('**/api/watch/log*', (r) => r.fulfill({ json: { text: 'hello from the log\n' } }))
  await page.goto('/apps')
  await expect(page.getByText('shop is down')).toBeVisible()
  await expect(page.getByText('It stopped with an error.').first()).toBeVisible()
  await page.getByRole('button', { name: /^Demo/ }).click()
  const row = page.getByRole('listitem').filter({ has: page.getByRole('button', { name: /^Demo/ }) })
  await expect(row.getByRole('link', { name: 'Control page' })).toHaveAttribute('href', 'http://127.0.0.1:9090')
  await shot(page, 'apps')
  await row.getByRole('button', { name: 'Stop', exact: true }).click()
  await expect(page.getByRole('dialog')).toContainText('Its 2 containers stop')
  await page.getByRole('button', { name: 'Cancel' }).click()
  expect(sent).toEqual([])
  await row.getByRole('button', { name: 'Stop', exact: true }).click(); await page.getByRole('dialog').getByRole('button', { name: 'Stop' }).click()
  await row.getByRole('button', { name: 'Restart' }).click()
  await row.getByRole('button', { name: 'Reset demo' }).click()
  await expect(page.getByRole('dialog')).toContainText('It all goes back.')
  await page.getByRole('dialog').getByRole('button', { name: 'Reset demo' }).click()
  await expect.poll(() => sent).toEqual([{ key: 'compose:demo', action: 'stop' }, { key: 'compose:demo', action: 'restart' }, { key: 'compose:demo', action: 'button', repo: 'demo', sha: SHA, button: 'Reset demo' }])
  await row.getByRole('button', { name: 'Logs of app' }).click()
  await expect(page.getByRole('dialog')).toContainText('hello from the log')
  await page.keyboard.press('Escape')
  Object.assign(w.items[0], { busy: 'Restarting…' })
  await expect(row.getByRole('button', { name: 'Restart', exact: true })).toBeDisabled()
  Object.assign(w.items[0], { busy: null, result: { ok: false, text: "Restart didn't work.", at: Date.now() / 1000, output: true } })
  await expect(row.getByText("Restart didn't work.")).toBeVisible()
  await page.getByRole('button', { name: /^locked/ }).click()
  await expect(page.getByRole('link', { name: 'Allow in Settings' })).toHaveAttribute('href', '/r/demo/settings#buttons')
  await page.getByRole('button', { name: /^Not running/ }).click(); await page.getByRole('button', { name: /^old/ }).click()
  await page.getByRole('button', { name: 'Start', exact: true }).click()
  await expect(page.getByRole('dialog')).toContainText('start everything in it: a, b')
  await page.getByRole('button', { name: 'Start all' }).click()
  await expect.poll(() => sent.at(-1)).toEqual({ key: 'compose:old', action: 'start' })
  await expect(page.getByRole('button', { name: /^shy/ })).toHaveCount(0)
  await page.getByRole('button', { name: 'Show 1 hidden' }).click()
  await expect(page.getByRole('button', { name: /^shy/ })).toBeVisible()
  // Putting away what is off
  Object.assign(w.items[2], { state: 'up', note: null })
  await expect(page.getByText('Nothing is down')).toBeVisible()
  const put: unknown[] = []
  await page.route('**/api/watch', (r) => { if (r.request().method() === 'PATCH') { put.push(r.request().postDataJSON()); w.items[3].hidden = true; return r.fulfill({ json: { ok: true } }) } return r.fulfill({ json: w }) })
  await page.getByRole('button', { name: 'Hide old' }).click()
  await expect(page.getByRole('dialog')).toContainText('Nothing is deleted')
  await page.getByRole('dialog').getByRole('button', { name: 'Hide' }).click()
  await expect.poll(() => put).toEqual([{ key: 'compose:old', hidden: true }])
  await page.getByRole('button', { name: 'Leave out 2 hidden' }).click()
  await expect(page.getByRole('button', { name: /^Not running/ })).toHaveCount(0)
  await expect(page.getByText('Everything is running')).toBeVisible()
})

test('background programs and ones opened when needed', async ({ page }) => {
  const now = Date.now() / 1000, sent: unknown[] = []
  const prog = (more: object) => ({ kind: 'program', repo: 'robots', sha: SHA, about: null, folder: '', path: null, port: null, state: 'stopped', since: null, locked: false, busy: null, result: null, ...more })
  const w = { ...WATCH(), items: [watched({ key: 'background:lume:Night watch', kind: 'background', name: 'Night watch', original: 'Night watch', repo: 'lume', folder: 'tools/watch', about: 'Tells me when something moves.', seen: now - 20 })],
    programs: [prog({ key: 'program:robots:Simulator', name: 'Simulator', about: 'A pretend robot.' }), prog({ key: 'program:robots:Locked', name: 'Locked', locked: true }), prog({ key: 'program:lume:Phone', name: 'Phone', kind: 'open', repo: 'lume', path: 'ios/My.xcodeproj' }), prog({ key: 'program:robots:Away', name: 'Away', state: 'elsewhere' })] as Record<string, unknown>[] }
  await page.route('**/api/watch', (r) => r.fulfill({ json: w }))
  await page.route('**/api/watch/do', (r) => { sent.push(r.request().postDataJSON()); return r.fulfill({ json: { ok: true } }) })
  await page.goto('/apps')
  await expect(page.getByText('Everything is running')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Background programs' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Running', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: /^Night watch/ }).click()
  const row = page.getByRole('listitem').filter({ has: page.getByRole('button', { name: /^Night watch/ }) })
  await expect(row).toContainText('Tells me when something moves.')
  await expect(row.getByRole('link', { name: 'See its code' })).toHaveAttribute('href', '/r/lume?path=tools%2Fwatch')
  for (const name of ['Start', 'Stop', 'Restart', 'Hide']) await expect(row.getByRole('button', { name, exact: true })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Allow in Settings' })).toHaveAttribute('href', '/r/robots/settings#buttons')
  await expect(page.getByText('Started outside Nook')).toBeVisible()
  await shot(page, 'programs')
  await page.getByRole('button', { name: 'Start Simulator' }).click()
  await page.getByRole('button', { name: 'Open Phone in Xcode' }).click()
  await expect.poll(() => sent).toEqual([{ key: 'program:robots:Simulator', action: 'start', sha: SHA }, { key: 'program:lume:Phone', action: 'open', sha: SHA }])
  Object.assign(w.programs[0], { state: 'up', since: now - 5, result: { ok: true, text: 'Started.', at: now, output: true } })
  await page.getByRole('button', { name: 'Stop Simulator' }).click()
  await expect.poll(() => sent.at(-1)).toEqual({ key: 'program:robots:Simulator', action: 'stop', sha: SHA })
  Object.assign(w.items[0], { state: 'down', note: 'It is running, but has done nothing since 21:41 on 24 December.' })
  await expect(page.getByText('Night watch is down')).toBeVisible()
  await expect(page.getByText(/has done nothing since/)).toBeVisible()
  await page.keyboard.press('ControlOrMeta+k'); await page.keyboard.type('simul')
  await expect(page.getByRole('option', { name: /Simulator/ })).toBeVisible()
})

test('watching a web address', async ({ page, nook }) => {
  const url = `http://127.0.0.1:${nook.port + 7}/`
  await page.goto('/apps')
  await page.getByRole('button', { name: 'Watch a web address' }).click()
  await page.getByLabel('Address').fill('ftp://x'); await page.getByRole('button', { name: 'Watch', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('Enter a web address')
  await page.getByLabel('Address').fill(url); await page.getByRole('button', { name: 'Watch', exact: true }).click()
  const row = page.getByRole('listitem').filter({ hasText: `127.0.0.1:${nook.port + 7}` }).first()
  await expect(row).toBeVisible()
  await row.getByRole('button').first().click(); await row.getByRole('button', { name: 'Edit' }).click()
  await page.getByLabel('Name').fill('My site'); await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('button', { name: /^My site/ })).toBeVisible()
  await page.getByRole('button', { name: 'Notifications on', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Notifications off', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Stop watching' }).click(); await page.getByRole('dialog').getByRole('button', { name: 'Stop watching' }).click()
  await expect(page.getByRole('button', { name: /^My site/ })).toHaveCount(0)
})

test('connecting Cloudflare, and what can go wrong @every', async ({ page, nook }) => {
  const key = 'cfut_' + 'k'.repeat(40), may = { dns: false, key: true }
  const zone = (id: string, name: string) => ({ id, name, account: { id: 'acc', name: 'My account' } })
  const cloudflare = createServer((req, res) => {
    const path = req.url!.split('?')[0], ok = may.key && req.headers.authorization === `Bearer ${key}` && (may.dns || !path.endsWith('/dns_records'))
    const result = path === '/zones' ? [zone('a', 'example.com'), zone('b', 'another.dev')] : path.endsWith('/organizations') ? { auth_domain: 'me.cloudflareaccess.com' } : path.endsWith('/verify') ? { status: 'active' } : []
    res.writeHead(ok ? 200 : 403); res.end(JSON.stringify({ success: ok, errors: ok ? [] : [{ code: 1, message: 'no' }], result: ok ? result : null }))
  })
  await new Promise<void>((r) => cloudflare.listen(nook.port + 9, '127.0.0.1', r))
  try {
    await page.goto('/apps')
    await page.getByRole('link', { name: 'Public links' }).click()
    await expect(page).toHaveURL(/\/apps\/links$/); await expect(page.getByText('Connecting puts nothing online')).toBeVisible()
    const main = page.getByRole('main'), connect = main.getByRole('button', { name: 'Connect', exact: true }), field = main.getByLabel('Cloudflare key')
    // Cloudflare's page opens with these filled in
    const to = new URL((await main.getByRole('link', { name: 'Make a key at Cloudflare' }).getAttribute('href'))!)
    expect(to.origin + to.pathname).toBe('https://dash.cloudflare.com/profile/api-tokens')
    expect(JSON.parse(to.searchParams.get('permissionGroupKeys')!)).toEqual([{ key: 'argotunnel', type: 'edit' }, { key: 'access', type: 'edit' }, { key: 'access_acct', type: 'edit' }, { key: 'dns', type: 'edit' }, { key: 'zone', type: 'read' }])
    await main.getByText('The permissions it needs').click(); await expect(main.getByRole('listitem')).toHaveCount(5)
    await expect(field).toHaveAttribute('type', 'password')
    await field.fill('cfut_' + 'x'.repeat(40)); await connect.click()
    await expect(main.getByRole('alert')).toContainText("doesn't accept this key")
    await field.fill(key); await connect.click()
    await expect(main.getByRole('radio')).toHaveCount(2)
    await connect.click(); await expect(main.getByRole('alert')).toContainText('Choose a domain')
    await shot(page, 'links-choose')
    await main.getByText('example.com', { exact: true }).click(); await connect.click()
    await expect(main.getByRole('alert')).toContainText('missing a permission: Zone: DNS: Edit')
    may.dns = true; await connect.click()
    await expect(main.getByRole('heading', { name: 'Connected to example.com' })).toBeVisible()
    await expect(main).toContainText('me.cloudflareaccess.com'); await expect(field).toHaveCount(0)
    await expect(main.getByRole('list', { name: 'What the key can see' }).getByText('Nook can see these')).toHaveCount(4)
    await shot(page, 'links')
    expect(JSON.stringify(await nook.api('GET', '/cloudflare'))).not.toContain(key)
    // the key is deleted at Cloudflare
    may.key = false; await main.getByRole('button', { name: 'Check again' }).click()
    await expect(main.getByRole('alert')).toContainText("doesn't accept this key"); await expect(field).toBeVisible(); await expect(main.getByText('Nook can see these')).toHaveCount(0)
    await shot(page, 'links-problem')
    may.key = true; await main.getByRole('button', { name: 'Check again' }).click()
    await expect(main.getByRole('heading', { name: 'Connected to example.com' })).toBeVisible()
    // as on another Mac, after a restore
    rmSync(`${nook.dir}/keychain`); await page.reload()
    await expect(main).toContainText("isn't in this Mac's Keychain"); await expect(field).toBeVisible()
    await main.getByRole('button', { name: 'Disconnect' }).click(); await page.getByRole('dialog').getByRole('button', { name: 'Disconnect' }).click()
    await expect(main.getByRole('heading', { name: 'Connect Cloudflare', exact: true })).toBeVisible()
  } finally { cloudflare.closeAllConnections(); cloudflare.close() }
})

test('sharing an app with people you choose @every', async ({ page, nook }) => {
  const key = 'cfut_' + 'k'.repeat(40), here = { dns: new Map<string, any>(), apps: new Map<string, any>(), hold: null as Promise<void> | null, away: false }, port = nook.port + 6
  let n = 0
  const cloudflare = createServer(async (req, res) => {
    let text = ''; for await (const x of req) text += x
    const url = new URL(req.url!, 'http://x'), part = url.pathname.split('/'), body = text ? JSON.parse(text) : null, say = (status: number, out: unknown, head = {}) => { res.writeHead(status, head); res.end(JSON.stringify(out)) }
    if (part[1] === 'outside') return [...here.apps.values()].some((a) => a.domain === part[2]) ? say(302, {}, { Location: 'https://me.cloudflareaccess.com/cdn-cgi/access/login' }) : say(200, {})
    if (here.away) return say(503, {})
    const store = { dns_records: here.dns, apps: here.apps }[part.find((p) => p === 'dns_records' || p === 'apps') ?? ''], id = part.at(-1)!
    let result: any = []
    if (url.pathname === '/zones') result = [{ id: 'z', name: 'example.com', account: { id: 'acc', name: 'My account' } }]
    else if (url.pathname === '/zones/z') result = { id: 'z', name_servers: [] }
    else if (id === 'organizations') result = { auth_domain: 'me.cloudflareaccess.com' }
    else if (id === 'verify') result = { status: 'active' }
    else if (id === 'identity_providers') result = [{ id: 'pin', type: 'onetimepin' }]
    else if (id === 'revoke_tokens') result = {}
    else if (part.includes('cfd_tunnel') && req.method === 'POST') { await here.hold; result = { id: 'tunnel-1' } }
    else if (part.includes('cfd_tunnel')) result = id === 'cfd_tunnel' ? [] : { id }
    else if (store && req.method === 'POST') { const i = `id${++n}`; store.set(i, { ...body, id: i, aud: 'mark' }); result = store.get(i) }
    else if (store && req.method === 'PUT') { store.set(id, { ...store.get(id), ...body }); result = store.get(id) }
    else if (store && req.method === 'DELETE') { result = { id }; store.delete(id) }
    else if (store) result = store.get(id) ?? [...store.values()]
    say(200, { success: true, errors: [], result })
  })
  await new Promise<void>((r) => cloudflare.listen(nook.port + 9, '127.0.0.1', r))
  try {
    const { name } = await nook.repo('recipe', { 'index.html': 'hello', [FLOW]: `on: push\njobs:\n  ship:\n    deploy: {type: static, port: ${port}, folder: .}\n` })
    const share = page.getByRole('button', { name: 'Share', exact: true }), dialog = page.getByRole('dialog'), main = page.getByRole('main')
    await page.goto(`/r/${name}/apps`)
    await expect(page.getByText('Live')).toBeVisible({ timeout: 20000 })
    // What is missing is asked for first, one thing at a time
    await share.click(); await expect(dialog).toContainText('Connect your account once')
    await expect(dialog.getByRole('link', { name: 'Connect Cloudflare' })).toBeVisible(); await dialog.getByRole('button', { name: 'Close' }).click()
    await nook.api('PUT', '/cloudflare', { key }); await page.reload()
    await share.click(); await expect(dialog).toContainText('brew install cloudflared'); await dialog.getByRole('button', { name: 'Close' }).click()
    writeFileSync(`${nook.dir}/cloudflared`, `#!/usr/bin/env python3
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class Ready(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"readyConnections":4}')
    def log_message(self, *_): pass
HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--metrics") + 1].split(":")[1])), Ready).serve_forever()
`, { mode: 0o755 })
    await page.reload(); await share.click()
    // The form
    await expect(dialog.getByLabel('Name')).toHaveValue(name); await expect(dialog).toContainText(`${name}.example.com`)
    await expect(dialog.getByLabel('Turn it off after')).toHaveValue('24'); await dialog.getByLabel('Name').fill('recipes'); await dialog.getByLabel('Who can open it').fill('me@example.com\nnot an address')
    await dialog.getByRole('button', { name: 'Turn on link' }).click()
    await expect(dialog.getByRole('alert')).toContainText("isn't an email address")
    await dialog.getByLabel('Who can open it').fill('me@example.com, Friend@example.com'); await shot(page, 'share')
    let go = () => {}; here.hold = new Promise((r) => { go = r })
    await dialog.getByRole('button', { name: 'Turn on link' }).click()
    await expect(main.getByText('Turning on')).toBeVisible(); await expect(main.getByRole('status')).toContainText('Connecting this Mac'); await expect(share).toHaveCount(0)
    go(); await expect(main.getByText('Public link on')).toBeVisible()
    await expect(main.getByRole('link', { name: 'recipes.example.com' })).toHaveAttribute('href', 'https://recipes.example.com')
    expect([...here.apps.values()][0].policies[0].include).toEqual([{ email: { email: 'me@example.com' } }, { email: { email: 'friend@example.com' } }])
    await shot(page, 'share-on')
    // How long it stays on
    await expect(main).toContainText('turns off in 24 hours')
    await main.getByRole('button', { name: 'Change time' }).click(); await dialog.getByLabel('Turn it off after').selectOption('1 week'); await shot(page, 'share-time'); await dialog.getByRole('button', { name: 'Save' }).click()
    await expect(main).toContainText('turns off in 7 days')
    await main.getByRole('button', { name: 'Change time' }).click(); await dialog.getByLabel('Turn it off after').selectOption('Only when I turn it off'); await dialog.getByRole('button', { name: 'Save' }).click()
    await expect(main).toContainText('stays on until you turn it off')
    // Who can open it, from the other page
    await page.goto('/apps/links'); await expect(main.getByRole('heading', { name: 'Shared apps' })).toBeVisible(); await expect(main).toContainText('2 people can open it')
    await main.getByRole('button', { name: 'Who can open it' }).click(); await dialog.getByLabel('Who can open it').fill('me@example.com'); await dialog.getByRole('button', { name: 'Save' }).click()
    await expect(main).toContainText('me@example.com can open it')
    expect([...here.apps.values()][0].policies[0].include).toHaveLength(1)
    await main.getByRole('button', { name: 'Disconnect' }).click(); await dialog.getByRole('button', { name: 'Disconnect' }).click()
    await expect(page.getByText('Turn off your public links first')).toBeVisible()
    // Off, while Cloudflare can't be reached
    here.away = true; await main.getByRole('button', { name: 'Turn off' }).click()
    await expect(main.getByRole('alert')).toContainText('The link is off.'); await shot(page, 'share-left')
    here.away = false; await main.getByRole('button', { name: 'Try again' }).click()
    await expect(main).toContainText('Nothing is shared'); expect([here.dns.size, here.apps.size]).toEqual([0, 0])
    await nook.api('DELETE', '/cloudflare')
  } finally { cloudflare.closeAllConnections(); cloudflare.close(); rmSync(`${nook.dir}/cloudflared`, { force: true }) }
})

test('what the page says about links that need a look', async ({ page }) => {
  await page.route('**/api/links', (r) => r.fulfill({ json: LINKS })); await page.goto('/apps/links')
  const main = page.getByRole('main')
  await expect(main.getByRole('alert').filter({ hasText: 'email check was changed' })).toBeVisible(); await expect(main.getByText('Needs a look')).toBeVisible()
  await expect(main).toContainText('turns off in 22 hours'); await expect(main).toContainText(/It couldn't be opened from .+ to .+ This Mac was asleep\./)
  await expect(main).toContainText("The app itself isn't answering")
  await page.setViewportSize({ width: 1280, height: 1500 }); await shot(page, 'links-states')
})

test('search by keyboard, and the theme @every', async ({ page, nook }) => {
  const { name } = await nook.repo('findme', FILES)
  await page.goto('/')
  await expect(page.getByRole('link', { name }).first()).toBeVisible()
  await page.keyboard.press('ControlOrMeta+k')
  await page.getByRole('combobox').fill('findme')
  await expect(page.getByRole('option').first()).toContainText(name)
  await shot(page, `search-${test.info().project.name}`)
  await page.getByRole('combobox').fill(`${name} comm`)
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(new RegExp(`/r/${name}/commits`))
  await page.keyboard.press('ControlOrMeta+k'); await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const theme = () => page.evaluate(() => document.documentElement.dataset.theme)
  expect(await theme()).toBe('light')
  const pick = page.getByRole('group', { name: 'Theme' })
  await expect(pick.getByRole('radio', { name: 'Auto' })).toBeChecked()
  await page.emulateMedia({ colorScheme: 'dark' }); await expect.poll(theme).toBe('dark') // it follows the Mac
  await page.emulateMedia({ colorScheme: 'light' }); await expect.poll(theme).toBe('light')
  await pick.getByText('Dark').click()
  expect(await theme()).toBe('dark')
  await page.reload()
  expect(await theme()).toBe('dark')
})

test('on a phone', async ({ page, nook }) => {
  const { name, dir } = await nook.repo('small', FILES)
  await nook.push(dir, { 'c.txt': 'c' }, 'A commit with a message that is much too long to fit on one line of a phone')
  nook.git(dir, 'switch', '-qc', 'side'); await nook.push(dir, { 'a/rather/long/way/down/to/a/file.txt': 'x\n'.repeat(3) }, 'A change with quite a long description that has to fit', 'side')
  await page.setViewportSize({ width: 375, height: 760 })
  await page.route('**/api/links', (r) => r.fulfill({ json: LINKS }))
  for (const u of ['/', `/r/${name}`, `/r/${name}/file?path=app.py`, `/r/${name}/commits`, `/r/${name}/branches`, `/r/${name}/review?branch=side`, `/r/${name}/pipelines`, `/r/${name}/settings`, '/apps', '/apps/links', '/backup', '/new']) {
    await page.goto(u); await expect(page.getByRole('heading').first()).toBeVisible()
    expect(await page.evaluate(() => [...document.querySelectorAll('main *')].filter((e) => document.documentElement.scrollWidth > innerWidth && e.getBoundingClientRect().right > innerWidth).slice(0, 5).map((e) => e.outerHTML.slice(0, 200))), `${u} fits`).toEqual([])
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${u} fits`).toBe(true)
  }
  await page.goto(`/r/${name}`); await expect(page.locator('.md h1')).toBeVisible(); await shot(page, 'phone')
  await page.getByRole('button', { name: 'Open the menu' }).click()
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Runs', exact: true }).click()
  await expect(page).toHaveURL(/runs/)
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeHidden()
})

test('connecting a phone, which then only reads', async ({ page, nook, browser }) => {
  const wf = JOB('echo "from the phone test"')
  const { name, dir } = await nook.repo('pocket', { ...FILES, [FLOW]: wf }, { mac: true })
  nook.git(dir, 'switch', '-qc', 'side'); await nook.push(dir, { 'b.txt': 'b' }, 'Something on the side', 'side')
  await expect.poll(async () => (await nook.api('GET', `/runs?repo=${name}`)).runs.filter((r: { status: string }) => r.status === 'success').length, { timeout: 30_000 }).toBe(2)
  const run = (await nook.api('GET', `/runs?repo=${name}`)).runs[0].id, at = `http://localhost:${nook.port + 4}`
  // on the Mac: what to do depends on how far Tailscale is
  const tailscale = (serve: object, state = 'Running') => writeFileSync(`${nook.dir}/tailscale`, `#!/bin/sh\n[ "$1" = serve ] && echo '${JSON.stringify(serve)}' || echo '{"BackendState":"${state}"}'\n`, { mode: 0o755 })
  await page.goto('/phone')
  await expect(page.getByText('Install it on this Mac')).toBeVisible()
  tailscale({})
  await expect(page.getByText(`tailscale serve --bg ${nook.port + 4}`)).toBeVisible()
  tailscale({ Web: { 'mac.tail1.ts.net:443': { Handlers: { '/': { Proxy: `http://127.0.0.1:${nook.port + 4}` } } } } })
  await expect(page.getByRole('region', { name: 'Web version' })).toContainText('https://mac.tail1.ts.net')
  await expect(page.getByRole('region', { name: 'iPhone app' })).toContainText('NOOK_ADDRESS = mac.tail1.ts.net')
  await page.getByRole('button', { name: 'Make a code' }).click()
  const code = await page.getByRole('status', { name: 'Code' }).innerText()
  await shot(page, 'phone-on-mac')

  // on the phone
  const context = await browser.newContext({ viewport: { width: 393, height: 852 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true, colorScheme: 'dark', userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)' }), phone = await context.newPage()
  const bad: string[] = []
  phone.on('pageerror', (e) => bad.push(String(e)))
  phone.on('response', (r) => { if (r.status() >= 400 && !r.url().endsWith('/pair')) bad.push(`${r.status()} ${r.url()}`) })
  phone.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) bad.push(m.text()) })
  await phone.goto(at)
  await expect(phone.getByRole('heading', { name: 'Connect to Nook' })).toBeVisible()
  await shot(phone, 'phone-pair')
  await phone.getByLabel('Code').fill('1'); await phone.getByRole('button', { name: 'Connect' }).click()
  await expect(phone.getByRole('alert')).toContainText("didn't work")
  await phone.getByLabel('Code').fill(code); await phone.getByRole('button', { name: 'Connect' }).click()
  await expect(phone.getByRole('heading', { name: 'Repos', exact: true })).toBeVisible()
  await expect(page.getByText('Your phone is connected.')).toBeVisible()

  // apps in each state, as Nook would describe them
  const now = Date.now() / 1000, app = (key: string, name: string, kind: string, more: object) => ({ key, name, original: name, kind, repo: null, about: null, note: null, state: 'up', since: now - 9000, seen: null, alert: true, hidden: false, url: null, link: null, ports: [], parts: [], buttons: [], locked: [], busy: null, result: null, mem: 178e6, cpu: 1, ms: null, ...more })
  await phone.route('**/api/watch', (r) => r.fulfill({ json: { ready: true, docker: true, alerts: true, disk: { free_gb: 85, used_pct: 83, low: false }, events: [], programs: [], items: [
    app('app:1', 'a-shop-with-a-long-name', 'nook', { ports: [8090] }), app('docker:db', 'The shop database', 'docker', { ports: [8091], parts: [{ container: 'db-1', name: 'db', state: 'up' }], buttons: [{ repo: name, sha: 'x', name: 'Empty it', confirm: null }] }), app('site:1', 'example.com', 'site', { url: 'https://example.com', state: 'down', note: 'No answer' })] } }))
  await phone.route('**/api/apps', (r) => r.fulfill({ json: { apps: [{ id: 1, name: 'a-shop-with-a-long-name', type: 'docker', port: 8090, status: 'running', desired: 'running', note: null, updated: now, release_id: 2, repo: name, number: 2, sha: 'a'.repeat(40), message: 'Second', branch: 'main', released: now, run_id: run,
    releases: [2, 1].map((n) => ({ id: n, run_id: run, number: n, sha: 'a'.repeat(40), message: `Version ${n}`, status: 'ready', error: null, created: now })) }] } }))

  const allowed = /^(Open the menu|Search.*|Say it|More|Show \d+ hidden|Not running.*)$/ // the only buttons there are, next to rows that open
  for (const [u, shown] of [['/', name], ['/runs', 'Something on the side'], [`/run/${run}`, 'Say it'], ['/apps', 'example.com is down'], [`/r/${name}`, 'See the guide'], [`/r/${name}/file?path=app.py`, 'def hello'], [`/r/${name}/commits`, 'First commit'],
    [`/r/${name}/branches`, 'side'], [`/r/${name}/review?branch=side`, 'You can merge it on your Mac.'], [`/r/${name}/pipelines`, 'Runs on every push'], [`/r/${name}/apps`, 'Nothing deployed yet']] as const) {
    await phone.goto(at + u)
    await expect(phone.getByRole('main')).toContainText(shown)
    if (u === '/apps') { await shot(phone, 'phone-apps-closed'); for (const n of [/a-shop/, /shop database/, /example.com/]) await phone.getByRole('button', { name: n }).click(); await expect(phone.getByText('Version 1')).toBeVisible() }
    await shot(phone, 'phone-' + (u.replace(name, 'repo').replace(/\W+/g, '-').replace(/^-|-$/g, '') || 'home'))
    expect(await phone.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${u} fits`).toBe(true)
    const buttons = await phone.getByRole('button').evaluateAll((all) => all.filter((b) => !b.hasAttribute('aria-expanded') && !b.hasAttribute('aria-pressed')).map((b) => (b.getAttribute('aria-label') ?? b.textContent ?? '').trim()))
    expect(buttons.filter((b) => !allowed.test(b)), `${u} only reads`).toEqual([])
    const links = await phone.locator('a:visible').evaluateAll((all) => all.map((a) => a.getAttribute('href')!))
    expect(links.filter((l) => /^\/(new|backup|phone|apps\/links)|\/edit\?|\/settings(#|$)|localhost/.test(l)), `${u} links`).toEqual([])
  }
  await phone.goto(`${at}/run/${run}`)
  await phone.getByRole('button', { name: 'Say it' }).click()
  await expect(phone.getByRole('log')).toContainText('from the phone test')
  for (const u of ['/new', '/backup', '/phone', '/apps/links', `/r/${name}/settings`]) { await phone.goto(at + u); await expect(phone.getByRole('heading', { name: 'There is no page at this address' })).toBeVisible() }
  expect(bad).toEqual([])

  // removed on the Mac: the phone has to ask again
  await phone.goto(at)
  await page.getByRole('button', { name: 'Remove iPhone' }).click()
  await page.getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(phone.getByRole('heading', { name: 'Connect to Nook' })).toBeVisible()
  await context.close()
})

test('when Nook stops and starts again', async ({ page, nook }) => {
  test.info().annotations.push({ type: 'errors-expected' })
  const { name } = await nook.repo('off', FILES)
  await page.goto(`/r/${name}`)
  await expect(page.getByRole('link', { name: 'app.py' })).toBeVisible()
  await nook.stop()
  await expect(page.getByRole('alert')).toContainText("Nook isn't running", { timeout: 10000 })
  await expect(page.getByRole('link', { name: 'app.py' })).toBeVisible()
  await nook.start()
  await expect(page.getByRole('alert')).toHaveCount(0, { timeout: 10000 })
})

for (const theme of ['light', 'dark']) test(`everyone can use it: contrast, names and roles, ${theme}`, async ({ page, nook }) => {
  const { name, dir } = await nook.repo('axe', { ...FILES, [FLOW]: JOB('echo hi; exit 1') }, { mac: true })
  await expect.poll(async () => (await nook.api('GET', `/repos/${name}`)).tests, { timeout: 20000 }).toBe('failed')
  const id = (await nook.api('GET', `/repos/${name}`)).runs[0].id, sha = (await nook.api('GET', `/repos/${name}`)).branches[0].sha
  nook.git(dir, 'switch', '-qc', 'side'); await nook.push(dir, { 'b.txt': 'b' }, 'On the side', 'side')
  await page.route('**/api/watch', (r) => r.fulfill({ json: WATCH() }))
  await page.route('**/api/links', (r) => r.fulfill({ json: LINKS }))
  const found: string[] = []
  await page.addInitScript((t) => localStorage.setItem('nook-theme', t), theme)
  for (const u of ['/', `/r/${name}`, `/r/${name}/file?path=app.py`, `/r/${name}/commit/${sha}`, `/r/${name}/commits`, `/r/${name}/branches`, `/r/${name}/review?branch=side`, `/r/${name}/pipelines`, `/r/${name}/edit?new=1&pipeline=1`, `/r/${name}/settings`, `/run/${id}`, '/apps', '/apps/links', '/backup', '/new']) {
    await page.goto(u); await expect(page.getByRole('heading').first()).toBeVisible(); await page.waitForTimeout(350)
    if (u === '/apps') await page.getByRole('button', { name: /^Demo/ }).click()
    const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze()
    for (const v of violations) found.push(`${theme} ${u}: ${v.id}: ${v.nodes.slice(0, 3).map((n) => n.html.slice(0, 140) + ' ' + (n.any[0]?.message ?? '')).join(' | ')}`)
    if (theme === 'dark') await shot(page, 'dark-' + (u.split('?')[0].replace(name, 'r').replace(sha, 'sha').replace(/\W+/g, '-') || 'home'))
  }
  expect(found).toEqual([])
})

test('speed: pages open at once', async ({ page, nook }) => {
  const { name, dir } = await nook.repo('fast', { ...FILES, ...Object.fromEntries(Array.from({ length: 60 }, (_, i) => [`src/m${i}.py`, FILES['app.py']])), [FLOW]: JOB('true') }, { mac: true })
  for (let i = 0; i < 40; i++) nook.git(dir, 'commit', '--allow-empty', '-qm', `c${i}`)
  await nook.push(dir, { 'z.txt': 'z' }, 'last')
  await page.goto('/'); await expect(page.getByRole('link', { name }).first()).toBeVisible()
  const time = (href: string, want: string) => page.evaluate(async ([href, want]) => {
    const a = [...document.querySelectorAll<HTMLAnchorElement>('a')].find((x) => x.getAttribute('href') === href)!
    if (!a) throw new Error('no link to ' + href)
    a.dispatchEvent(new PointerEvent('pointerover', { bubbles: true })); await new Promise((r) => setTimeout(r, 90)) // a hand takes longer than this to click
    const t = performance.now(); a.click()
    while (!document.querySelector('main')!.textContent!.includes(want)) { if (performance.now() - t > 5000) throw new Error('slow: ' + href); await new Promise((r) => requestAnimationFrame(r)) }
    return Math.round(performance.now() - t)
  }, [href, want])
  const b = `/r/${name}`, out: Record<string, number> = {}
  for (const [k, u, want] of [['repo', b, 'Last change'], ['commits', b + '/commits', 'c39'], ['pipelines', b + '/pipelines', 'New pipeline'], ['apps', b + '/apps', 'Nothing deployed yet'], ['settings', b + '/settings', 'Save secret'], ['code again', b, 'Last change'], ['folder', b + '?path=src', 'm59.py'], ['runs', '/runs', 'Test'], ['all apps', '/apps', 'Watch a web address'], ['home', '/', 'Recent runs']] as const) out[k] = await time(u, want).catch((e) => { throw new Error(k + ': ' + e.message) })
  console.log('click to display, ms:', JSON.stringify(out))
  for (const [k, ms] of Object.entries(out)) expect(ms, k).toBeLessThan(100)
})

test('full backup: setting up, bringing back a repo, then everything @every', async ({ page, nook }) => {
  test.setTimeout(90_000)
  const { name, dir } = await nook.repo('precious', FILES), folder = `${nook.dir}/drive/Nook`
  await nook.api('PUT', `/repos/${name}/secrets`, { name: 'TOKEN', value: 'hidden words' })
  await page.goto('/')
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Backup' }).click()
  await expect(page.getByRole('heading', { name: 'Keep a full copy of everything' })).toBeVisible()
  await shot(page, 'backup-setup')
  const first = page.getByRole('button', { name: 'Save and make the first backup' })
  await page.getByLabel('Folder', { exact: true }).fill(folder)
  await page.getByLabel('Backup password').fill('correct horse battery')
  await page.getByLabel('Type it again').fill('correct horse')
  await first.click()
  await expect(page.getByRole('alert')).toContainText("aren't the same")
  await page.getByLabel('Type it again').fill('correct horse battery')
  await first.click()
  await expect(page.getByRole('heading', { name: 'Last backup just now' })).toBeVisible()
  await expect(page.getByText('Encrypted, and checked that it opens')).toBeVisible()
  await expect(page.getByText(/on the same disk as Nook/)).toBeVisible()
  await shot(page, 'backup')
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])

  // settings
  await page.getByLabel('Keep the newest').selectOption('5')
  await page.getByLabel('How often').selectOption('7')
  await expect.poll(async () => { const f = await nook.api('GET', '/full'); return [f.keep, f.every] }).toEqual([5, 7])
  await page.getByRole('switch', { name: 'Back up by itself' }).click()
  await expect(page.getByRole('switch', { name: 'Back up by itself' })).toHaveAttribute('aria-checked', 'false')

  // a wrong password, then what is in it
  await nook.api('DELETE', `/repos/${name}`)
  await page.getByRole('button', { name: 'Restore…' }).first().click()
  await page.getByLabel('Its password').fill('wrong password')
  await page.getByRole('button', { name: 'Open', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText("doesn't open this backup")
  await page.getByLabel('Its password').fill('correct horse battery')
  await page.getByRole('button', { name: 'Open', exact: true }).click()
  await expect(page.getByRole('heading', { name: /^Backup from/ })).toBeVisible()
  await shot(page, 'backup-contents')
  expect((await new AxeBuilder({ page }).include('dialog').analyze()).violations).toEqual([])
  await page.getByRole('button', { name: `Restore ${name}` }).click()
  await page.getByRole('button', { name: `Open ${name}` }).click()
  await expect(page.getByRole('link', { name: 'app.py' })).toBeVisible()

  // everything, from the file's address: Nook restarts, and the page finds it again
  await nook.push(dir, { 'newer.txt': 'x' }, 'Newer than the backup')
  const file = (await nook.api('GET', '/full')).files[0].path
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Backup' }).click()
  await page.getByRole('button', { name: 'Restore from a file' }).click()
  await page.getByLabel('Backup file').fill(file)
  await page.getByRole('button', { name: 'Next' }).click()
  await page.getByLabel('Its password').fill('correct horse battery')
  await page.getByRole('button', { name: 'Open', exact: true }).click()
  await page.getByRole('button', { name: 'Restore everything' }).click()
  const sure = page.getByRole('dialog').filter({ hasText: 'Restore everything?' })
  await sure.getByRole('textbox').fill('restore')
  await sure.getByRole('button', { name: 'Restore everything' }).click()
  await expect(page.getByRole('heading', { name: /^Nook is back as it was/ })).toBeVisible({ timeout: 30_000 })
  await shot(page, 'backup-restored')
  await page.getByRole('button', { name: 'Got it' }).click()
  await expect(page.getByRole('heading', { name: /^Nook is back as it was/ })).toBeHidden()
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name }).click()
  await expect(page.getByRole('link', { name: 'app.py' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'newer.txt' })).toHaveCount(0)
})

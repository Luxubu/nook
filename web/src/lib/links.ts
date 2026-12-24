import { enc, qs } from './api'

/** The address of a page in a repo. */
export const at = (repo: string, page = '', o: Parameters<typeof qs>[0] = {}) => `/r/${enc(repo)}${page}${qs(o)}`

const dec = (s: string) => { try { return decodeURIComponent(s) } catch { return s } }

/** README links and pictures are relative to the repo, so point them at the right Nook pages. */
export function fixLinks(html: string, repo: string, ref: string | null, folder: string) {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  const full = (u: string) => {
    const out: string[] = []
    for (const s of (u.startsWith('/') ? u : `${folder}/${u}`).split('/')) { if (s === '..') out.pop(); else if (s && s !== '.') out.push(s) }
    return out.join('/')
  }
  const local = (u: string) => !!u && !/^([a-z][a-z0-9+.-]*:|\/\/|#)/i.test(u)
  doc.querySelectorAll('a[href]').forEach((a) => {
    const u = a.getAttribute('href')!
    if (local(u)) { const f = dec(u.split(/[?#]/)[0]); a.setAttribute('href', at(repo, !f || f.endsWith('/') ? '' : '/file', { ref, path: full(f) })) }
    else if (!u.startsWith('#')) { a.setAttribute('target', '_blank'); a.setAttribute('rel', 'noopener noreferrer') }
  })
  doc.querySelectorAll('img[src]').forEach((i) => {
    const u = i.getAttribute('src')!
    if (local(u)) i.setAttribute('src', `/api/repos/${enc(repo)}/raw${qs({ ref, path: full(dec(u.split(/[?#]/)[0])) })}`)
  })
  return doc.body.innerHTML
}
